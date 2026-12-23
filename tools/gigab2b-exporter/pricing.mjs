export function parseEuro(text) {
  if (!/(?:€|\bEUR\b)/i.test(text)) return null;
  const match = text.match(/\d[\d.,\s\u00a0]*/);
  if (!match) return null;
  let value = match[0].trim().replace(/\s/g, '');
  const lastComma = value.lastIndexOf(',');
  const lastPeriod = value.lastIndexOf('.');
  if (lastComma >= 0 && lastPeriod >= 0) {
    value = lastComma > lastPeriod ? value.replace(/\./g, '').replace(',', '.') : value.replace(/,/g, '');
  } else if (/[.,]\d{3}(?:[.,]\d{3})*$/.test(value)) {
    value = value.replace(/[.,]/g, '');
  } else {
    value = value.replace(',', '.');
  }
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : null;
}

export function platformFee(rates, { weight, order, tier, delivery }) {
  const index = [1, 2, 5, 10, 15, 20, 25, 30].findIndex(limit => weight <= limit);
  if (!Number.isFinite(weight) || weight <= 0 || index < 0) {
    throw new Error('请输入大于 0 且不超过 30 kg 的计费重量，或改用手填物流费。');
  }
  const key = order === 'CBT' ? `CBT|${tier}|上门 & PUDO` : `标准|${tier}|${delivery}`;
  const fee = rates[key]?.[index];
  if (!Number.isFinite(fee)) throw new Error('运费表里没有这个配送组合。');
  return fee;
}

export function pricing(input, target) {
  const { cost, other, currency, fee, shipping, ads, returnCost, commission, vat, fx,
    fxLoss, affiliate, returns, vatShare } = input;
  for (const amount of [cost, other, fee, shipping, ads, returnCost]) {
    if (!Number.isFinite(amount) || amount < 0) throw new Error('请填写有效的成本和费用，可为 0。');
  }
  for (const rate of [commission, vat, fxLoss, affiliate, returns, vatShare]) {
    if (!Number.isFinite(rate) || rate < 0 || rate > 1) throw new Error('费率须在 0% 到 100% 之间。');
  }
  if (!Number.isFinite(fx) || fx <= 0 || fxLoss >= 1 || returns >= 1) {
    throw new Error('汇率须大于 0，汇损率和退货率须低于 100%。');
  }
  if (!Number.isFinite(target) || target < 0 || target >= 1) {
    throw new Error('目标净利率须在 0% 到 100% 之间，且低于 100%。');
  }
  const settlementFx = fx * (1 - fxLoss);
  const retained = 1 - returns;
  const costRmb = (currency === 'EUR' ? cost * fx : cost) + other;
  const slope = retained * (1 - vat / (1 + vat) * vatShare - commission - affiliate);
  const netSalesSlope = retained / (1 + vat);
  const fixed = costRmb / settlementFx + ads + fee + returnCost * returns -
    retained * shipping / (1 + vat) + retained * shipping * commission;
  const denominator = slope - target * netSalesSlope;
  if (denominator <= 0) throw new Error('按当前费率，无法反推出可用售价。请核对目标净利率或费率。');
  const rawPrice = fixed / denominator;
  const targetPrice = Math.max(0.01, Math.ceil(rawPrice * 100 - 1e-8) / 100);

  function atPrice(sale) {
    if (!Number.isFinite(sale) || sale <= 0) return null;
    const profitEur = sale * slope - fixed;
    return { profitRmb: profitEur * settlementFx, margin: profitEur / (sale * netSalesSlope) };
  }

  return { targetPrice, breakEven: Math.max(0, Math.ceil(fixed / slope * 100 - 1e-8) / 100),
    ...atPrice(targetPrice), fee, atPrice };
}
