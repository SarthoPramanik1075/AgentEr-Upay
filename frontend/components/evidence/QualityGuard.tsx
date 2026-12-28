"use client";
import { ShieldCheck } from "lucide-react";
import { ErrorState, NeuCard, NeuTable, Skeleton, Td, Th, Tr, cx } from "@/components/neu";
import type { DictKey } from "@/lib/dict.en";
import { useI18n } from "@/lib/i18n";
import type { QualityEvidence } from "@/lib/types";
import { useApi } from "@/lib/useApi";

/** Module M5: injected faults, detection rate, false alarms on clean data, and forecast error with and without the guard. */
export function QualityGuard() {
  const { t, fmt } = useI18n();
  const { data, error, reload } = useApi<QualityEvidence>("/admin/quality-evidence", { live: false });
  if (error) return <ErrorState message={error.message} onRetry={reload} />;
  if (!data) return <Skeleton className="h-64" />;
  const p = (x: number | null | undefined, d = 0) => (x == null ? "–" : fmt.pct(x * 100, d));
  const clean = data.detection.clean;
  const kinds = Object.keys(data.detection).filter((k) => k !== "clean");
  return (
    <NeuCard className="flex flex-col gap-3">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold"><ShieldCheck size={17} aria-hidden className="text-accent" />{t("dqe.title")}</h2>
        <p className="text-xs text-muted">{t("dqe.sub", { n: fmt.num(clean.trials), fa: p(clean.rate, 1) })}</p>
      </div>
      <NeuTable caption={t("dqe.title")}>
        <thead><tr>
          <Th>{t("dqe.col.fault")}</Th><Th>{t("dqe.col.caught")}</Th>
          <Th>{t("dqe.col.err_bad")}</Th><Th>{t("dqe.col.err_guard")}</Th><Th>{t("dqe.col.err_base")}</Th><Th>{t("dqe.col.err_clean")}</Th>
        </tr></thead>
        <tbody>
          {kinds.map((k) => {
            const d = data.detection[k];
            const e = data.forecast_error[k] ?? {};
            const designed = data.designed_to_catch.includes(k);
            return (
              <Tr key={k} className={cx(!designed && "text-muted")}>
                <Td>{t(`dqe.f.${k}` as DictKey)}</Td>
                <Td className="tabular">{p(d.rate, 1)} <span className="text-xs text-muted">({fmt.num(d.detected)}/{fmt.num(d.trials)})</span></Td>
                <Td className="tabular">{p(e.model_on_faulty_data?.wape, 1)}</Td>
                <Td className="tabular font-bold">{p(e.guarded?.wape, 1)}</Td>
                <Td className="tabular">{p(e.baseline_first_design?.wape, 1)}</Td>
                <Td className="tabular">{p(e.model_on_clean_data?.wape, 1)}</Td>
              </Tr>
            );
          })}
        </tbody>
      </NeuTable>
      <p className="text-xs text-muted">{t("dqe.note")}</p>
    </NeuCard>
  );
}
