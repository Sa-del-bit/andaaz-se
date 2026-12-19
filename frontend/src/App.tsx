import { useEffect, useState } from "react";
import { ChefHat, CheckCircle2, AlertCircle, Layers, Mic, Eye, Sparkles } from "lucide-react";
import { api } from "./services/api";
import type { ConfigReadinessResponse, HealthResponse } from "./types";

const PLANNED_MODULES = [
  {
    icon: Mic,
    title: "Capture & Transcribe",
    phase: "Phases 2–3",
    description: "Record or upload video/audio to Amazon S3 and generate timestamped transcripts with Amazon Transcribe.",
  },
  {
    icon: Eye,
    title: "Gesture & Readiness Vision",
    phase: "Phase 4",
    description: "Extract key frames for Gesture-to-Measurement estimation and Cooking Readiness cue detection via Bedrock.",
  },
  {
    icon: Sparkles,
    title: "Strands Recipe Agent",
    phase: "Phases 5–6",
    description: "Combine transcript, visual cues, text & audio notes; flag missing quantities for user confirmation.",
  },
  {
    icon: Layers,
    title: "Saved Recipe Library",
    phase: "Phase 7",
    description: "Persist beginner-friendly recipes with timestamps, visual cues, and approximate quantities.",
  },
];

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [config, setConfig] = useState<ConfigReadinessResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;

    async function checkBackend() {
      try {
        const [healthRes, configRes] = await Promise.all([
          api.getHealth(),
          api.getConfigReadiness(),
        ]);
        if (active) {
          setHealth(healthRes);
          setConfig(configRes);
          setError(null);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "Backend unreachable");
        }
      }
    }

    checkBackend();
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900">
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-600 text-white">
              <ChefHat className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight">Andaaz Se</h1>
              <p className="text-xs text-stone-500">Traditional Recipe Preservation Platform</p>
            </div>
          </div>
          <span className="rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800 ring-1 ring-amber-200">
            Foundation Stage
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-5xl space-y-8 px-6 py-10">
        <section className="space-y-3">
          <h2 className="text-2xl font-semibold tracking-tight">
            Preserve family recipes—without losing the feel.
          </h2>
          <p className="max-w-2xl text-sm leading-relaxed text-stone-600">
            This foundation workspace connects the React + TypeScript frontend to the FastAPI backend.
            AWS services (Amazon S3, Transcribe, Bedrock) and Strands Agents will be wired in dedicated phases
            with real SDK integrations—no mock fallbacks.
          </p>
        </section>

        <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-stone-500">
            Backend Connectivity
          </h3>

          {error ? (
            <div className="mt-4 flex items-start gap-3 rounded-xl bg-red-50 p-4 text-sm text-red-800">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <p className="font-medium">FastAPI backend not reachable</p>
                <p className="mt-1 text-xs text-red-700">
                  Target: <code>{api.baseUrl}</code> — {error}. Start the backend server to verify readiness.
                </p>
              </div>
            </div>
          ) : health && config ? (
            <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <StatusTile
                label="API Status"
                value={health.status.toUpperCase()}
                detail={`${health.service} (${health.environment})`}
                ready={health.status === "ok"}
              />
              <StatusTile
                label="Database"
                value={health.database_backend}
                detail="SQLAlchemy 2.0 compatible"
                ready
              />
              <StatusTile
                label="AWS Region"
                value={config.aws_region}
                detail={`Credentials: ${config.aws_credentials_source}`}
                ready={config.aws_credentials_source !== "default_chain_or_unset"}
              />
              <StatusTile
                label="Amazon S3 Bucket"
                value={config.s3_bucket_configured ? "Configured" : "Not set"}
                detail="Set S3_BUCKET_NAME in backend/.env"
                ready={config.s3_bucket_configured}
              />
              <StatusTile
                label="Amazon Bedrock Model"
                value={config.bedrock_model_configured ? "Configured" : "Not set"}
                detail="Set BEDROCK_MODEL_ID in backend/.env"
                ready={config.bedrock_model_configured}
              />
              <StatusTile
                label="Transcribe Language"
                value={config.transcribe_language_code}
                detail={config.identify_language ? "Auto-identify enabled" : "Fixed language code"}
                ready
              />
            </div>
          ) : (
            <p className="mt-4 text-sm text-stone-500">Checking backend status…</p>
          )}
        </section>

        <section className="space-y-4">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-stone-500">
            Upcoming Pipeline Modules
          </h3>
          <div className="grid gap-4 sm:grid-cols-2">
            {PLANNED_MODULES.map(({ icon: Icon, title, phase, description }) => (
              <div
                key={title}
                className="rounded-2xl border border-stone-200 bg-white p-5"
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2.5">
                    <Icon className="h-4 w-4 text-amber-600" />
                    <h4 className="font-medium text-stone-900">{title}</h4>
                  </div>
                  <span className="text-xs font-medium text-stone-400">{phase}</span>
                </div>
                <p className="mt-2 text-sm text-stone-600">{description}</p>
              </div>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
}

function StatusTile({
  label,
  value,
  detail,
  ready,
}: {
  label: string;
  value: string;
  detail: string;
  ready: boolean;
}) {
  return (
    <div className="rounded-xl border border-stone-100 bg-stone-50 p-3.5">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-stone-500">{label}</span>
        {ready ? (
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
        ) : (
          <AlertCircle className="h-4 w-4 text-amber-600" />
        )}
      </div>
      <p className="mt-1 text-sm font-semibold text-stone-900">{value}</p>
      <p className="mt-0.5 text-xs text-stone-500">{detail}</p>
    </div>
  );
}
