"use client";
import { BellRing, Users } from "lucide-react";
import { ErrorState, NeuBadge, NeuCard, NeuTable, Skeleton, Td, Th, Tr, cx } from "@/components/neu";
import type { DictKey } from "@/lib/dict.en";
import { useI18n } from "@/lib/i18n";
import type { AlertEvidence, Fairness } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const TRIGGERS = ["system_high", "system_high_or_watch", "habit_below_30pct", "fixed_threshold"] as const;

/** Alert precision / recall against recorded stock-outs, compared with two simple triggers. Offline, synthetic. */
export function AlertQuality() {
  const { t, fmt } = useI18n();
  const { data, error, reload } = useApi<AlertEvidence>("/admin/alert-evidence", { live: false });
  if (error) return <ErrorState message={error.message} onRetry={reload} />;
  if (!data) return <Skeleton className="h-56" />;
  const p = (x: number | null) => (x == null ? "–" : fmt.pct(x * 100, 0));
  return (
    <NeuCard className="flex flex-col gap-3">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold"><BellRing size={17} aria-hidden className="text-accent" />{t("al.title")}</h2>
        <p className="text-xs text-muted">{t("al.sub", { start: fmt.date(data.period.start), end: fmt.date(data.period.end), n: fmt.num(data.lookback_days) })}</p>
      </div>
      <NeuTable caption={t("al.title")}>
        <thead><tr><Th>{t("al.col.trigger")}</Th><Th>{t("al.col.recall")}</Th><Th>{t("al.col.precision")}</Th><Th>{t("al.col.episodes")}</Th><Th>{t("al.col.lead")}</Th></tr></thead>
        <tbody>
          {TRIGGERS.map((k) => {
            const o = data.triggers[k].overall;
            return (
              <Tr key={k} className={cx(k === "system_high" && "font-bold")}>
                <Td>{t(`al.trig.${k}` as DictKey)}</Td>
                <Td className="tabular">{p(o.recall)} <span className="text-xs font-normal text-muted">({fmt.num(o.caught)}/{fmt.num(o.events)})</span></Td>
                <Td className="tabular">{p(o.precision_7d)}</Td>
                <Td className="tabular">{fmt.num(o.episodes_per_agent_week, 2)}</Td>
                <Td className="tabular">{o.median_lead_days == null ? "–" : fmt.num(o.median_lead_days)}</Td>
              </Tr>
            );
          })}
        </tbody>
      </NeuTable>
      <p className="text-xs text-muted">{t("al.note")}</p>
    </NeuCard>
  );
}

/** Error, calibration, alert quality and stock-out change per agent type, and alert quality per volume tercile. */
export function FairnessView() {
  const { t, fmt } = useI18n();
  const { data, error, reload } = useApi<Fairness>("/admin/fairness", { live: false });
  if (error) return <ErrorState message={error.message} onRetry={reload} />;
  if (!data) return <Skeleton className="h-64" />;
  const p = (x: number | null, d = 0) => (x == null ? "–" : fmt.pct(x * 100, d));
  const covTone = (x: number | null) => (x == null ? "" : Math.abs(x - data.target_coverage80) <= 0.05 ? "text-ok" : "text-watch");
  return (
    <NeuCard className="flex flex-col gap-4">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold"><Users size={17} aria-hidden className="text-accent" />{t("fair.title")}</h2>
        <p className="text-xs text-muted">{t("fair.sub")}</p>
      </div>
      <NeuTable caption={t("fair.title")}>
        <thead><tr>
          <Th>{t("fair.col.group")}</Th><Th>{t("fair.col.wape")}</Th><Th>{t("fair.col.cov")}</Th>
          <Th>{t("al.col.recall")}</Th><Th>{t("al.col.precision")}</Th><Th>{t("fair.col.so")}</Th>
        </tr></thead>
        <tbody>
          {data.by_tier.map((r) => (
            <Tr key={r.tier}>
              <Td>
                {t(`tier.${r.tier}` as DictKey)} <span className="text-xs text-muted">({fmt.num(r.agents)})</span>
                {r.small_group && <NeuBadge className="ml-2" tone="neutral">{t("fair.small")}</NeuBadge>}
              </Td>
              <Td className="tabular">{p(r.wape_co, 1)}</Td>
              <Td className={cx("tabular", covTone(r.coverage80_co))}>{p(r.coverage80_co)}</Td>
              <Td className="tabular">{p(r.alert_recall)}</Td>
              <Td className="tabular">{p(r.alert_precision_7d)}</Td>
              <Td className="tabular whitespace-nowrap">{r.stockout_days_habit == null ? "–" : `${fmt.num(r.stockout_days_habit)} → ${fmt.num(r.stockout_days_hybrid ?? 0)}`}</Td>
            </Tr>
          ))}
        </tbody>
      </NeuTable>
      <div className="flex flex-col gap-2">
        <h3 className="text-sm font-bold">{t("fair.vol.title")}</h3>
        <NeuTable caption={t("fair.vol.title")}>
          <thead><tr><Th>{t("fair.col.group")}</Th><Th>{t("al.col.recall")}</Th><Th>{t("al.col.precision")}</Th><Th>{t("fair.col.rate")}</Th></tr></thead>
          <tbody>
            {data.by_volume.map((v) => (
              <Tr key={v.tercile}>
                <Td>{t(`fair.vol.${v.tercile}` as DictKey)} <span className="text-xs text-muted">({fmt.num(v.agents)})</span></Td>
                <Td className="tabular">{p(v.alert_recall)}</Td>
                <Td className="tabular">{p(v.alert_precision_7d)}</Td>
                <Td className="tabular">{p(v.alert_rate, 1)}</Td>
              </Tr>
            ))}
          </tbody>
        </NeuTable>
      </div>
      <p className="text-xs text-muted">{t("fair.note")}</p>
    </NeuCard>
  );
}
