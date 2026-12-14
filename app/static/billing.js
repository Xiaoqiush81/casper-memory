import { loadSection } from "./panels.js?v=79";
import { $, api, toast } from "./ui.js";

export function initBilling(onPrices) {
  $("#billingGroup").addEventListener("change", () => loadBilling().catch(error => toast(error.message)));

  async function loadBilling() {
    const group = $("#billingGroup").value;
    const read = () => api(group ? "/api/billing?group=" + group : "/api/billing");
    const card = $("#billingForm").closest(".billing-card");
    return loadSection(card, "用量预算", read, renderBill);
  }

  function renderBill(bill) {
    const rows = $("#billingRows");
    rows.hidden = !$("#billingGroup").value;
    rows.replaceChildren(...bill.groups.map(item => {
      const line = document.createElement("p");
      const cny = item.estimated_cost_cny ? " · ¥" + item.estimated_cost_cny.toFixed(5) : "";
      const pending = item.unpriced_requests ? " · 待定价 " + item.unpriced_requests : "";
      line.textContent = `${item.label} · ${item.requests} 次 · ${item.estimated_cost_usd.toFixed(5)}${cny}${pending} · 输入 ${item.input_tokens}（缓存 ${item.cached_input_tokens}）/ 输出 ${item.output_tokens}`;
      return line;
    }));
    onPrices(bill.model_prices);
    $("#billingPeriod").value = bill.monthly ? "month" : "all";
    $("#billingStop").value = bill.stop_at_budget ? "stop" : "warn";
    const warning = bill.remaining_usd === 0 ? "预算已用完" :
      bill.budget_usd && bill.estimated_cost_usd >= bill.budget_usd * 0.8 ? "预算已用 ≥80%" : "";
    const used = Number(bill.estimated_cost_usd).toFixed(4);
    const remaining = bill.remaining_usd == null ? "未设额度" : `剩 $${Number(bill.remaining_usd).toFixed(2)}`;
    $("#billingWarning").hidden = !warning;
    $("#billingWarning").textContent = warning;
    $("#billingIndicator").textContent = warning || `计费 $${Number(bill.estimated_cost_usd).toFixed(2)}`;
    const cache = `${(Number(bill.cache_hit_rate) * 100).toFixed(1)}% 缓存命中`;
    const cny = Number(bill.estimated_cost_cny) ? ` · ¥${Number(bill.estimated_cost_cny).toFixed(4)}` : "";
    const tokens = `输入 ${Number(bill.input_tokens || 0).toLocaleString()}（缓存 ${Number(bill.cached_input_tokens || 0).toLocaleString()}）/ 输出 ${Number(bill.output_tokens || 0).toLocaleString()}`;
    $("#billingSummary").textContent = `${bill.monthly ? "本月" : "累计"} ${bill.requests} 次 · 已估 $${used}${cny} · ${remaining} · ${cache} · ${tokens}${bill.unpriced_requests ? ` · ${bill.unpriced_requests} 次待定价` : ""}`;
    $("#billingBudget").value = bill.budget_usd ?? "";
  }

  $("#billingForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const raw = $("#billingBudget").value;
    const bill = await api("/api/billing", { method: "PUT", body: JSON.stringify({ budget_usd: raw ? Number(raw) : null, monthly: $("#billingPeriod").value === "month", stop_at_budget: $("#billingStop").value === "stop" }) });
    if ($("#billingGroup").value) await loadBilling();
    else renderBill(bill);
    toast("计费额度已保存");
  });
  return loadBilling;
}
