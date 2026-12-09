"""
SafeSite Africa — Pôle IA
Orchestrateur du pipeline IA (Document 06, contrat SAFESITE-INT-001).

  Image → preprocessor → detector (ONNX) → spatial → rule_engine → risk_engine
        → alert_engine → JSON Détection + Incident(s) + Alerte(s)

Utilisation en ligne de commande, depuis la racine D:\\SAFESITE_AFRICA :

    python -m pole_ia.pipeline pole_ia/test/ouvrier.png --annotate
    python -m pole_ia.pipeline pole_ia/test --out pole_ia/test/resultats --annotate
    python -m pole_ia.pipeline frames/ --sequence      # images successives d'une même caméra

Utilisation dans du code (ex. serveur Flask du Raspberry Pi) :

    from pole_ia.pipeline import SafeSitePipeline
    pipe = SafeSitePipeline(device_id="safesite-device-001")
    result = pipe.process(image_bytes, image_id=..., storage_uri=..., captured_at=...)
    result["detection"], result["incidents_created"], result["alerts"]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

if __package__ in (None, ""):  # exécution directe : python pole_ia/pipeline.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "pole_ia"

import cv2
import numpy as np

from pole_ia.core.alert_engine import AlertEngine, Outbox
from pole_ia.core.contracts import (BBox, DetectedObject, Detection, ImageRef, ModelInfo,
                                    ProcessingError, SceneAnalysis, new_uuid, to_iso)
from pole_ia.core.detector import DEFAULT_MODEL_PATH, Detector
from pole_ia.core.preprocessor import ImageError, prepare
from pole_ia.core.risk_engine import RiskEngine
from pole_ia.core.rule_engine import CONFIG_DIR, RuleEngine, ZoneContext
from pole_ia.core.scene_analyzer import SceneAnalyzer, load_scene_analyzer
from pole_ia.core.spatial import SceneObservation, SpatialAnalyzer

DEFAULT_DEVICE_ID = "safesite-device-001"


class SafeSitePipeline:
    def __init__(
        self,
        device_id: str = DEFAULT_DEVICE_ID,
        config_dir: Union[str, Path] = CONFIG_DIR,
        model_path: Union[str, Path] = DEFAULT_MODEL_PATH,
        temporal_confirmation: bool = True,
        outbox_dir: Union[str, Path, None] = None,
        detector: Optional[Detector] = None,
        scene_analyzer: Optional[SceneAnalyzer] = None,
        site_id: Optional[str] = None,
        alert_channels: Optional[List[str]] = None,
    ):
        config_dir = Path(config_dir)
        self.device_id = device_id
        self.temporal_confirmation = temporal_confirmation
        self.detector = detector or Detector(model_path)
        self.spatial = SpatialAnalyzer()
        self.scene_analyzer = scene_analyzer if scene_analyzer is not None else load_scene_analyzer()
        self.rules = RuleEngine(config_dir / "local_rules.json")
        self.risk = RiskEngine(config_dir / "risk_config.json")
        outbox = Outbox(outbox_dir) if outbox_dir else None
        self.alerts = AlertEngine(config_dir / "alert_config.json", outbox=outbox)
        if alert_channels is not None:
            self.alerts.available = set(alert_channels)
        with open(config_dir / "site_zones.json", encoding="utf-8") as fh:
            self.site = json.load(fh)
        if site_id:
            self.site["site_id"] = site_id

    def reset(self) -> None:
        """Oublie l'historique temporel et les incidents ouverts (images indépendantes)."""
        self.rules.tracker.reset()
        self.alerts.reset()

    # ------------------------------------------------------------------
    def zone_for(self, zone_id: Optional[str] = None, device_id: Optional[str] = None) -> ZoneContext:
        device_id = device_id or self.device_id
        zid = zone_id or self.site.get("devices", {}).get(device_id) or self.site.get("default_zone_id")
        for z in self.site.get("zones", []):
            if z["zone_id"] == zid:
                return ZoneContext(self.site["site_id"], zid, z.get("type", "GENERAL_AREA"),
                                   list(z.get("required_ppe", [])), list(z.get("restricted_areas", [])))
        raise ValueError(f"Zone inconnue dans site_zones.json : {zid!r}")

    # ------------------------------------------------------------------
    def process(
        self,
        source: Union[str, Path, bytes, np.ndarray],
        image_id: Optional[str] = None,
        captured_at: Optional[str] = None,
        storage_uri: Optional[str] = None,
        zone_id: Optional[str] = None,
        now: Optional[float] = None,
        device_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        device_id = device_id or self.device_id
        now = time.time() if now is None else now
        ts = to_iso(datetime.fromtimestamp(now, tz=timezone.utc))
        image_id = image_id or new_uuid()
        captured_at = captured_at or ts
        zone = self.zone_for(zone_id, device_id)
        model_info = ModelInfo(self.detector.model_name, self.detector.model_version, 0)

        # 1. Validation et prétraitement
        try:
            prepared = prepare(source, self.detector.input_size)
        except ImageError as err:
            det = Detection(
                device_id=device_id,
                image=ImageRef(image_id, captured_at, 0, 0, storage_uri),
                model=model_info, processing_status="failed", timestamp=ts,
                error=ProcessingError(err.code, err.message),
            )
            return self._result(det.to_dict(), None, [], [], None, zone, quality=None)

        h, w = prepared.original.shape[:2]
        image_ref = ImageRef(image_id, captured_at, w, h, storage_uri)

        # 2. Inférence
        try:
            raw, inference_ms = self.detector.detect(prepared)
        except Exception as exc:  # erreur d'inférence explicite, jamais une liste vide silencieuse
            det = Detection(device_id=device_id, image=image_ref, model=model_info,
                            processing_status="failed", timestamp=ts,
                            error=ProcessingError("INFERENCE_FAILED", "Échec de l'inférence du modèle.",
                                                  str(exc)))
            return self._result(det.to_dict(), None, [], [], None, zone, quality=prepared.quality)
        model_info.inference_time_ms = inference_ms

        # 3. Analyse spatiale
        scene = self.spatial.analyze(raw, (w, h), zone.restricted_areas)

        # 3 bis. Analyse de scène complémentaire (CLIP), seulement si la scène est ambiguë.
        scene_analysis = SceneAnalysis(enabled=False)
        if self.scene_analyzer.enabled and self.scene_analyzer.should_run(scene):
            try:
                labels = self.scene_analyzer.analyze(prepared.original)
                scene_analysis = SceneAnalysis(True, self.scene_analyzer.model_name, labels)
                for lab in labels:
                    scene.flags["SCENE_" + lab["label"].upper()] = lab["confidence"]
            except Exception:
                scene_analysis = SceneAnalysis(enabled=False)   # analyse facultative : jamais bloquante

        # 4. JSON Détection (contrat section 4)
        objects: List[DetectedObject] = []
        persons = iter(p for p in scene.persons if not p.inferred)
        for d in raw:
            attrs: Dict[str, str] = {}
            if d.class_name == "person":
                p = next(persons)
                attrs = {"helmet": p.helmet.state, "safety_vest": p.safety_vest.state}
            objects.append(DetectedObject(d.class_id, d.class_name, d.confidence,
                                          BBox(*d.box), attrs))
        detection = Detection(device_id=device_id, image=image_ref, model=model_info,
                              detections=objects, scene_analysis=scene_analysis, timestamp=ts).to_dict()

        # 5. Règles HSE → 6. Risk Engine → 7. Alertes
        matches = self.rules.evaluate(scene, zone, device_id, now,
                                      low_visibility=prepared.quality.low_visibility,
                                      temporal_confirmation=self.temporal_confirmation)
        assessments = self.risk.assess_all(matches, zone)
        decision = self.alerts.process(assessments, detection, zone, device_id, now)
        return self._result(detection, scene, matches, assessments, decision, zone, prepared.quality)

    @staticmethod
    def _result(detection, scene, matches, assessments, decision, zone, quality) -> Dict[str, Any]:
        by_match = {id(a.match): a for a in assessments}
        candidates = []
        for m in matches:
            a = by_match.get(id(m))
            candidates.append({
                "rule_id": m.rule_id,
                "incident_type": m.incident_type,
                "subject": m.subject,
                "status": m.status,
                "confidence": m.confidence,
                "confirmed_frames": m.confirmed_frames,
                "minimum_frames": m.minimum_frames,
                "blocked_by": m.blocked_by,
                "verification_only": m.verification_only,
                "evidence": {k: round(v, 3) for k, v in sorted(m.flags.items())},
                "score": a.score if a else None,
                "level": a.level if a else None,
                "decision_confidence": a.decision_confidence if a else None,
                "requires_verification": a.requires_verification if a else None,
                "breakdown": a.breakdown if a else None,
            })
        return {
            "detection": detection,
            "incidents_created": decision.incidents_created if decision else [],
            "incidents_updated": decision.incidents_updated if decision else [],
            "alerts": decision.alerts if decision else [],
            "candidates": candidates,
            "zone": {"site_id": zone.site_id, "zone_id": zone.zone_id, "type": zone.zone_type},
            "quality": None if quality is None else {
                "brightness": quality.brightness, "blur_variance": quality.blur_variance,
                "warnings": quality.warnings},
            "_scene": scene,  # objet Python pour l'annotation, retiré avant export JSON
        }


# ----------------------------------------------------------------------
# Visualisation
# ----------------------------------------------------------------------

def annotate(img: np.ndarray, scene: Optional[SceneObservation], result: Dict[str, Any]) -> np.ndarray:
    out = img.copy()
    if scene is None:
        return out
    thick = max(2, int(round(min(out.shape[:2]) / 300)))
    for obj in scene.objects:
        if obj.class_name in ("person", "no_mask", "mask"):
            continue
        color = (0, 0, 255) if obj.class_name.startswith("no_") else (0, 200, 0)
        if obj.class_name in ("vehicle", "machinery"):
            color = (200, 50, 200)
        x1, y1, x2, y2 = obj.box
        cv2.rectangle(out, (x1, y1), (x2, y2), color, 1)
    for p in scene.persons:
        bad = "missing" in (p.helmet.state, p.safety_vest.state) or p.restricted_areas
        color = (0, 0, 255) if bad else (0, 200, 0)
        x1, y1, x2, y2 = p.box
        cv2.rectangle(out, (x1, y1), (x2, y2), color, thick)
        label = f"casque:{p.helmet.state} gilet:{p.safety_vest.state}"
        cv2.putText(out, label, (x1 + 2, max(14, y1 + 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                    (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(out, label, (x1 + 2, max(14, y1 + 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                    color, 1, cv2.LINE_AA)
    banner = [f"{i['incident_type']} {i['risk']['score']} {i['risk']['level']}"
              for i in result["incidents_created"] + result["incidents_updated"]]
    for k, text in enumerate(banner or ["Aucun incident"]):
        y = out.shape[0] - 10 - 22 * k
        cv2.putText(out, text, (8, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(out, text, (8, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
    return out


# ----------------------------------------------------------------------
# Ligne de commande
# ----------------------------------------------------------------------

def _collect(paths: List[str]) -> List[Path]:
    files: List[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png")
                            and not f.stem.endswith(("_resultat", "_pipeline")))
        else:
            files.append(p)
    return files


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Pipeline IA SafeSite : image → JSON détection / incident / alerte")
    ap.add_argument("images", nargs="+", help="Images ou dossiers d'images")
    ap.add_argument("--device-id", default=DEFAULT_DEVICE_ID)
    ap.add_argument("--zone", default=None, help="zone_id de site_zones.json (sinon celle du dispositif)")
    ap.add_argument("--sequence", action="store_true",
                    help="Images successives d'une même caméra : active la confirmation sur plusieurs images")
    ap.add_argument("--interval", type=float, default=1.0, help="Secondes simulées entre deux images (--sequence)")
    ap.add_argument("--out", default=None, help="Dossier de sortie des JSON (défaut : à côté de l'image)")
    ap.add_argument("--annotate", action="store_true", help="Enregistre aussi une image annotée")
    ap.add_argument("--outbox", default=None, help="Dossier de file d'attente hors ligne (incidents / alertes)")
    args = ap.parse_args(argv)

    pipe = SafeSitePipeline(device_id=args.device_id, temporal_confirmation=args.sequence,
                            outbox_dir=args.outbox)
    pipe.detector.warmup()
    t0 = time.time()
    for k, path in enumerate(_collect(args.images)):
        if not args.sequence:
            pipe.reset()   # images sans lien entre elles : pas de déduplication croisée
        start = time.perf_counter()
        res = pipe.process(path, zone_id=args.zone, now=t0 + k * args.interval)
        total_ms = (time.perf_counter() - start) * 1000
        det = res["detection"]
        print(f"\n📸 {path.name} — {det['processing_status']} | inférence "
              f"{det['model']['inference_time_ms']} ms | total {total_ms:.0f} ms | "
              f"{len(det['detections'])} objet(s)")
        if det["error"]:
            print(f"   ❌ {det['error']['code']} : {det['error']['message']}")
        for c in res["candidates"]:
            print(f"   • {c['rule_id']} {c['incident_type']} [{c['subject']}] {c['status']} "
                  f"conf={c['confidence']:.2f} score={c['score']} {c['level'] or ''}")
        for inc in res["incidents_created"]:
            print(f"   🚨 INCIDENT {inc['incident_type']} score={inc['risk']['score']} {inc['risk']['level']}")
        for inc in res["incidents_updated"]:
            print(f"   ↻ incident mis à jour {inc['incident_type']} score={inc['risk']['score']}")
        for al in res["alerts"]:
            print(f"   📣 ALERTE {al['priority']} → {', '.join(al['channels'])}")

        out_dir = Path(args.out) if args.out else path.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        scene = res.pop("_scene")
        (out_dir / f"{path.stem}_pipeline.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.annotate and det["processing_status"] != "failed":
            img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
            ok, buf = cv2.imencode(".png", annotate(img, scene, res))
            if ok:
                buf.tofile(str(out_dir / f"{path.stem}_pipeline.png"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
