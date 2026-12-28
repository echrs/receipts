"use strict";

const DATE_MAX_AGE_DAYS = 60;
const SUM_TOLERANCE = 0.05;
const MS_PER_DAY = 24 * 60 * 60 * 1000;

function dateWarning(iso, now) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!match) return "No date could be read. Please enter it.";
  const receiptDay = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const ageDays = Math.round((today - receiptDay) / MS_PER_DAY);
  if (ageDays < 0) return "This date is in the future. Check the year.";
  if (ageDays > DATE_MAX_AGE_DAYS) return `This date is more than ${DATE_MAX_AGE_DAYS} days ago. Check the year and month.`;
  return null;
}

function sumCheck(items, total) {
  const cents = (n) => Math.round(n * 100);
  const sum = items.reduce((s, i) => s + cents(Number(i.line_total) || 0), 0) / 100;
  const diff = (cents(Number(total) || 0) - cents(sum)) / 100;
  return { sum, diff, ok: Math.abs(diff) <= SUM_TOLERANCE };
}

const receiptSumCheck = (receipt) => sumCheck([{ line_total: receipt.items_total }], receipt.total);

function unmatchedReceipts(receipts, { start, end }) {
  const unmatched = receipts.filter((r) => (!start || (r.date >= start && r.date <= end)) && !receiptSumCheck(r).ok);
  const offByCents = unmatched.reduce((sum, r) => sum + Math.round(Math.abs(receiptSumCheck(r).diff) * 100), 0);
  return { receipts: unmatched, offBy: offByCents / 100 };
}

const inputMoney = (n) => (Number(n) || 0).toFixed(2).replace(".", ",");

const SIGNED_AMOUNT = /^€?\s*([-−]?)\s*€?\s*([\d.,\s]*\d[.,]?)\s*€?$/;
const THOUSANDS_WITH_DOTS_OR_SPACES = /^[1-9]\d{0,2}([.\s])\d{3}(?:\1\d{3})*(?:,\d{0,2})?$/;
const THOUSANDS_WITH_COMMAS = /^[1-9]\d{0,2}(?:,\d{3})+\.\d{0,2}$/;
const NO_THOUSANDS = /^\d*(?:[.,]\d{0,2})?$/;

function parseAmount(text) {
  const [, sign, digits] = SIGNED_AMOUNT.exec(text.trim()) ?? [];
  if (!digits) return null;
  let plain;
  if (THOUSANDS_WITH_DOTS_OR_SPACES.test(digits)) plain = digits.replace(/[.\s]/g, "");
  else if (THOUSANDS_WITH_COMMAS.test(digits)) plain = digits.replace(/,/g, "");
  else if (NO_THOUSANDS.test(digits)) plain = digits;
  else return null;
  const amount = Number(plain.replace(",", "."));
  return sign ? -amount : amount;
}

function typedAmount(field, text) {
  const amount = parseAmount(text);
  return { [field]: amount ?? 0, unreadable_amount: amount === null ? text : undefined };
}

function amountError({ unreadable_amount: text }) {
  if (text === undefined) return null;
  if (!text.trim()) return "Enter an amount. Use 0 if it cost nothing.";
  return `Can't read "${text.trim()}" as an amount. Write it like 12,50 or 1.234,56.`;
}

const lineName = (item) => item.raw_name.trim() || item.clean_name.trim();
const isEmptyLine = (item) => !lineName(item) && !item.line_total && !(item.unreadable_amount || "").trim();

function lineErrors(item) {
  if (isEmptyLine(item)) return { name: null, amount: null };
  return {
    name: lineName(item) ? null : "This line has a price but no name. Add a name or remove the line.",
    amount: amountError(item),
  };
}

if (typeof module !== "undefined") {
  module.exports = {
    dateWarning, sumCheck, unmatchedReceipts, inputMoney, parseAmount, typedAmount, lineErrors,
    DATE_MAX_AGE_DAYS, SUM_TOLERANCE,
  };
}
