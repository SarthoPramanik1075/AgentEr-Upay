"use client";
import { CalendarClock } from "lucide-react";
import { ErrorState, NeuCard, NeuTable, Skeleton, Td, Th, Tr, cx } from "@/components/neu";
import type { DictKey } from "@/lib/dict.en";
import { useI18n } from "@/lib/i18n";
import type { EidEvidence } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const BELIEFS = ["true_date", "one_day_early", "one_day_late", "mix_true_and_early", "mix_true_and_late"] as const;

/** Module M4: what a wrong Eid date costs, and what mixing two dates gives back. Offline, synthetic. */
export function EidScenarios() {
  const { t, fmt } = useI18n();
  const { data, error, reload } = useApi<EidEvidence>("/admin/eid-evidence", { live: false });
  if (error) return <ErrorState message={error.message} onRetry={reload} />;
  if (!data) return <Skeleton className="h-64" />;
  const p = (x: number) => fmt.pct(x * 100, 0);
  return (
    <NeuCard className="flex flex-col gap-3">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold"><CalendarClock size={17} aria-hidden className="text-accent" />{t("eide.title")}</h2>
        <p className="text-xs text-muted">{t("eide.sub")}</p>
      </div>
      <NeuTable caption={t("eide.title")}>
        <thead><tr>
          <Th>{t("eide.col.belief")}</Th>
          {(["fitr", "adha"] as const).map((w) => <Th key={w}>{t(`eid.${w}` as DictKey)}: {t("eide.col.err")}</Th>)}
          {(["fitr", "adha"] as const).map((w) => <Th key={`c${w}`}>{t(`eid.${w}` as DictKey)}: {t("eide.col.cov")}</Th>)}
          <Th>{t("eide.col.short")}</Th><Th>{t("eide.col.hold")}</Th>
        </tr></thead>
        <tbody>
          {BELIEFS.map((k) => {
            const f = data.events.fitr.beliefs[k], a = data.events.adha.beliefs[k];
            return (
              <Tr key={k} className={cx(k.startsWith("mix") && "font-bold")}>
                <Td>{t(`eide.b.${k}` as DictKey)}</Td>
                <Td className="tabular">{fmt.num(f.pinball_near_eid, 3)}</Td>
                <Td className="tabular">{fmt.num(a.pinball_near_eid, 3)}</Td>
                <Td className="tabular">{p(f.coverage80_near_eid)}</Td>
                <Td className="tabular">{p(a.coverage80_near_eid)}</Td>
                <Td className="tabular">{p((f.shortfall_rate + a.shortfall_rate) / 2)}</Td>
                <Td className="tabular">{fmt.bdt((f.recommended_cash_mean + a.recommended_cash_mean) / 2)}</Td>
              </Tr>
            );
          })}
        </tbody>
      </NeuTable>
      <p className="text-xs text-muted">{t("eide.note")}</p>
    </NeuCard>
  );
}
