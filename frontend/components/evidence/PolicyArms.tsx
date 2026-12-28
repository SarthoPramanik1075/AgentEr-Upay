"use client";
import { Scale } from "lucide-react";
import { ErrorState, NeuCard, NeuTable, Skeleton, Td, Th, Tr, cx } from "@/components/neu";
import type { DictKey } from "@/lib/dict.en";
import { useI18n } from "@/lib/i18n";
import type { PolicyArm, PolicyArms as PolicyArmsData } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const TIERS = ["garment_urban", "market_urban", "remittance_urban", "university_urban", "rural"] as const;

/** The project plan's head-to-head: agent habit vs one fixed BDT threshold for everyone vs our hybrid, on identical demand. */
export function PolicyArms() {
  const { t, fmt } = useI18n();
  const { data, error, reload } = useApi<PolicyArmsData>("/admin/policy-arms", { live: false });
  if (error) return <ErrorState message={error.message} onRetry={reload} />;
  if (!data) return <Skeleton className="h-64" />;

  const arm = (k: PolicyArm["key"]) => data.arms.find((a) => a.key === k)!;
  const habit = arm("habit"), thr = arm("threshold"), hy = arm("hybrid");
  const label = (a: PolicyArm) => a.key === "threshold"
    ? t("arms.threshold", { cash: fmt.bdt(a.cash_threshold ?? 0), ef: fmt.bdt(a.efloat_threshold ?? 0) })
    : t(`arms.${a.key}` as DictKey);
  const change = (a: number, b: number) => `${fmt.signed(Math.round((100 * (a - b)) / Math.max(b, 1)))}%`;
  const best = data.best_threshold_in_sweep;
  const present = TIERS.filter((k) => habit.by_tier[k]);

  return (
    <NeuCard className="flex flex-col gap-4">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold"><Scale size={17} aria-hidden className="text-accent" />{t("arms.title")}</h2>
        <p className="text-xs text-muted">{t("arms.sub", { start: fmt.date(data.period.start), end: fmt.date(data.period.end), n: fmt.num(data.agents.length) })}</p>
      </div>

      <NeuTable caption={t("arms.title")}>
        <thead><tr><Th>{t("arms.col.approach")}</Th><Th>{t("eco.col.so")}</Th><Th>{t("eco.col.unserved")}</Th><Th>{t("eco.col.orders")}</Th></tr></thead>
        <tbody>
          {[habit, thr, hy].map((a) => (
            <Tr key={a.key} className={cx(a.key === "hybrid" && "font-bold")}>
              <Td>{label(a)}</Td>
              <Td className="tabular">{fmt.num(a.stockout_days)}</Td>
              <Td className="tabular">{fmt.num(a.unserved)}</Td>
              <Td className="tabular">{fmt.num(a.orders)}</Td>
            </Tr>
          ))}
        </tbody>
      </NeuTable>
      <p className="text-sm font-semibold">
        {t("arms.headline", { so: change(hy.stockout_days, thr.stockout_days), un: change(hy.unserved, thr.unserved), ord: change(hy.orders, thr.orders) })}
      </p>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <div className="flex flex-col gap-2">
          <h3 className="text-sm font-bold">{t("arms.sweep.title")}</h3>
          <p className="text-xs text-muted">{t("arms.sweep.sub")}</p>
          <NeuTable caption={t("arms.sweep.title")}>
            <thead><tr><Th>{t("arms.col.threshold")}</Th><Th>{t("eco.col.so")}</Th><Th>{t("eco.col.unserved")}</Th><Th>{t("eco.col.orders")}</Th></tr></thead>
            <tbody>
              {data.threshold_sweep.map((s) => (
                <Tr key={s.cash_threshold}>
                  <Td className="tabular">{fmt.bdt(s.cash_threshold)}</Td>
                  <Td className="tabular">{fmt.num(s.stockout_days)}</Td>
                  <Td className="tabular">{fmt.num(s.unserved)}</Td>
                  <Td className="tabular">{fmt.num(s.orders)}</Td>
                </Tr>
              ))}
            </tbody>
          </NeuTable>
          {best.stockout_days > hy.stockout_days && (
            <p className="text-xs font-semibold">{t("arms.sweep.note", { n: fmt.num(hy.stockout_days), cash: fmt.bdt(best.cash_threshold), so: fmt.num(best.stockout_days), orders: fmt.num(best.orders) })}</p>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <h3 className="text-sm font-bold">{t("arms.tier.title")}</h3>
          <p className="text-xs text-muted">{t("arms.tier.note")}</p>
          <NeuTable caption={t("arms.tier.title")}>
            <thead><tr><Th>{t("arms.col.tier")}</Th><Th>{t("arms.short.habit")}</Th><Th>{t("arms.short.threshold")}</Th><Th>{t("arms.short.hybrid")}</Th></tr></thead>
            <tbody>
              {present.map((k) => (
                <Tr key={k}>
                  <Td>{t(`tier.${k}` as DictKey)} <span className="text-xs text-muted">({fmt.num(habit.by_tier[k].agents)})</span></Td>
                  <Td className="tabular">{fmt.num(habit.by_tier[k].stockout_days)}</Td>
                  <Td className="tabular">{fmt.num(thr.by_tier[k].stockout_days)}</Td>
                  <Td className="tabular font-bold">{fmt.num(hy.by_tier[k].stockout_days)}</Td>
                </Tr>
              ))}
            </tbody>
          </NeuTable>
        </div>
      </div>
    </NeuCard>
  );
}
