-- CreateTable
CREATE TABLE "sop_events" (
    "event_id" TEXT NOT NULL,
    "event_type" TEXT NOT NULL,
    "session_id" TEXT NOT NULL,
    "procedure_id" TEXT NOT NULL,
    "step_id" TEXT,
    "device_id" TEXT NOT NULL,
    "site_id" TEXT,
    "zone_id" TEXT,
    "occurred_at" TIMESTAMP(3) NOT NULL,
    "received_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "source" TEXT NOT NULL,
    "actor_id" TEXT,
    "actor_role" TEXT,
    "risk_score" INTEGER NOT NULL,
    "risk_level" TEXT NOT NULL,
    "risk_rule_id" TEXT NOT NULL,
    "message" TEXT NOT NULL,
    "image_id" TEXT,
    "detection_id" TEXT,
    "details" JSONB,

    CONSTRAINT "sop_events_pkey" PRIMARY KEY ("event_id")
);

-- CreateIndex
CREATE INDEX "sop_events_session_id_occurred_at_idx" ON "sop_events"("session_id", "occurred_at");

-- CreateIndex
CREATE INDEX "sop_events_site_id_occurred_at_idx" ON "sop_events"("site_id", "occurred_at");

