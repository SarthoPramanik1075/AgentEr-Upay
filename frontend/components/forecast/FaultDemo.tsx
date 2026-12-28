"use client";
import { Bug, RotateCcw } from "lucide-react";
import { useState } from "react";
import { NeuButton, NeuCard, NeuSelect, useToast } from "@/components/neu";
import { api } from "@/lib/api";
import type { DictKey } from "@/lib/dict.en";
import { useI18n } from "@/lib/i18n";
import { useApi } from "@/lib/useApi";

type FaultKind = "spike_10x" | "missing_day" | "negative_flow" | "zero_flow" | "stuck_feed";
interface Faults { items: { agent_id: string; kind: FaultKind; date: string }[]; lag_days: number }
const KINDS: FaultKind[] = ["spike_10x", "missing_day", "negative_flow", "zero_flow", "stuck_feed"];

/** Demo control for the data-quality guard: make one recent ledger day of this agent bad (in memory only), or undo it. */
export function FaultDemo({ agentId, onChange }: { agentId: string; onChange: () => void }) {
  const { t, fmt } = useI18n();
  const toast = useToast();
  const { data, reload } = useApi<Faults>("/admin/data-faults", { live: false });
  const [kind, setKind] = useState<FaultKind>("spike_10x");
  const [busy, setBusy] = useState(false);
  const active = data?.items.find((f) => f.agent_id === agentId);

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try { await fn(); reload(); onChange(); } catch (e) { toast((e as Error).message, "error"); } finally { setBusy(false); }
  };
  const apply = () => run(() => api("/admin/data-faults", { method: "POST", body: { agent_id: agentId, kind } }));
  const clear = () => run(() => api(`/admin/data-faults/${agentId}`, { method: "DELETE" }));

  return (
    <NeuCard variant="inset" className="flex flex-col gap-2 !p-3">
      <h2 className="flex items-center gap-2 text-sm font-bold"><Bug size={15} aria-hidden className="text-accent" />{t("fault.title")}</h2>
      {active ? (
        <>
          <p className="text-xs">{t("fault.active", { what: t(`fault.k.${active.kind}` as DictKey), date: fmt.date(active.date) })}</p>
          <NeuButton icon={<RotateCcw size={14} />} loading={busy} onClick={clear}>{t("fault.clear")}</NeuButton>
        </>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <NeuSelect label={t("fault.kind")} value={kind} onChange={(e) => setKind(e.target.value as FaultKind)} className="min-w-48 flex-1">
            {KINDS.map((k) => <option key={k} value={k}>{t(`fault.k.${k}` as DictKey)}</option>)}
          </NeuSelect>
          <NeuButton loading={busy} onClick={apply}>{t("fault.apply")}</NeuButton>
        </div>
      )}
      <p className="text-xs text-muted">{t("fault.note", { n: fmt.num(data?.lag_days ?? 3) })}</p>
    </NeuCard>
  );
}
