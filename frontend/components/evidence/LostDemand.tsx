"use client";
import { FlaskConical } from "lucide-react";
import { ErrorState, NeuBadge, NeuCard, NeuTable, Skeleton, Td, Th, Tr, cx } from "@/components/neu";
import type { DictKey } from "@/lib/dict.en";
import { useI18n } from "@/lib/i18n";
import type { LostDemand as LostDemandData } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const MODELS = ["current_challenger", "m1_lost_demand", "oracle_true_demand"] as const;
const METHODS = ["served_only", "p75_floor", "conditional_median"] as const;

/** Module M1 (lost-demand correction): tested against an oracle on true demand and not adopted. Offline, synthetic. */
export function LostDemand() {
  const { t, fmt } = useI18n();
  const { data, error, reload } = useApi<LostDemandData>("/admin/lost-demand", { live: false });
  if (error) return <ErrorState message={error.message} onRetry={reload} />;
  if (!data) return <Skeleton className="h-64" />;
  const sp = (x: number) => `${x > 0 ? "+" : x < 0 ? "−" : ""}${fmt.pct(Math.abs(x) * 100, 1)}`;
  const p = (x: number, d = 0) => fmt.pct(x * 100, d);
  return (
    <NeuCard className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-base font-bold"><FlaskConical size={17} aria-hidden className="text-accent" />{t("ld.title")}</h2>
          <p className="text-xs text-muted">{t("ld.sub")}</p>
        </div>
        <NeuBadge tone="neutral">{t(data.adopted ? "ld.adopted" : "ld.not_adopted")}</NeuBadge>
      </div>
      <NeuTable caption={t("ld.models")}>
        <thead><tr>
          <Th>{t("ld.col.model")}</Th><Th>{t("ld.col.bias_co")}</Th><Th>{t("ld.col.bias_ci")}</Th>
          <Th>{t("ld.col.cov_co")}</Th><Th>{t("ld.col.wape")}</Th>
        </tr></thead>
        <tbody>
          {MODELS.map((k) => {
            const s = data.scores[k];
            return (
              <Tr key={k} className={cx(k === "current_challenger" && "font-bold")}>
                <Td>{t(`ld.m.${k}` as DictKey)}</Td>
                <Td className="tabular">{sp(s.co.stockout_days.bias)}</Td>
                <Td className="tabular">{sp(s.ci.stockout_days.bias)}</Td>
                <Td className="tabular">{p(s.co.stockout_days.coverage80)}</Td>
                <Td className="tabular">{p(s.co.normal_days.wape, 1)}</Td>
              </Tr>
            );
          })}
        </tbody>
      </NeuTable>
      <p className="text-xs text-muted">{t("ld.models.note")}</p>
      <div className="flex flex-col gap-2">
        <h3 className="text-sm font-bold">{t("ld.imp.title")}</h3>
        <NeuTable caption={t("ld.imp.title")}>
          <thead><tr><Th>{t("ld.col.method")}</Th><Th>{t("ld.col.recovered")}</Th><Th>{t("ld.col.error")}</Th></tr></thead>
          <tbody>
            {METHODS.map((k) => (
              <Tr key={k}>
                <Td>{t(`ld.imp.${k}` as DictKey)}</Td>
                <Td className="tabular">{p(data.imputation.co[k].lost_recovered)}</Td>
                <Td className="tabular">{p(data.imputation.co[k].mae_share, 1)}</Td>
              </Tr>
            ))}
          </tbody>
        </NeuTable>
        <p className="text-xs text-muted">{t("ld.imp.note", { n: fmt.num(data.imputation.co.days) })}</p>
      </div>
    </NeuCard>
  );
}
