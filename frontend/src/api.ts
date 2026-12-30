// Everything the website knows about the backend.
export type Status = "PENDING" | "HELD" | "BLOCKED" | "RELEASED" | "REJECTED" | "PAID";
export type Decision = "APPROVE" | "HOLD" | "BLOCK";
export type User = { user_id: number; username: string; role: "CLERK" | "MANAGER" };
export type Row = {
  payment_id: string; amount: number; requested_at: string; status: Status; invoice_number: string;
  vendor_id: string; vendor_name: string; risk_score: number | null; decision: Decision | null; summary: string | null;
};
export type Dashboard = {
  assessed: number; released: number; paid: number; money_ready: number; held: number; blocked: number; rejected: number; money_waiting: number; money_rejected: number;
  mine: number; imported: number; vendors: number; vendors_unverified: number; decisions: { decision: Decision; n: number }[]; by_day: { day: string; decision: Decision; n: number }[]; reasons: { rule: string; n: number }[]; urgent: Row[]; model_version: string | null;
};
export type Reports = { weeks: { week: string; n: number; money: number }[]; scores: { band: number; n: number }[]; vendors: { vendor_id: string; vendor_name: string; n: number }[]; reasons: { rule: string; n: number }[] };
export type Push = { fact: string; text: string; push: number };
export type Contact = { contact_id: string; channel: "PHONE" | "EMAIL"; value: string; current: boolean; safe: boolean; reason: string };
export type Check = { id: string; label: string; needs_contact: boolean; relevant: boolean };
export type AuditEntry = { audit_id: number; payment_id: string | null; event: string; actor: string; details: Record<string, unknown>; created_at: string; row_hash: string };
export type Policy = Record<string, number>;
export type Account = { account_id: string; account_number: string; ifsc: string; added_at: string; verified_at: string | null };
export type Order = { po_id: string; item: string; quantity: number; unit_price: number; approved_amount: number; order_date: string; billed?: number };
export type Details = {
  payment: {
    payment_id: string; invoice_id: string; amount: number; destination_account: string; destination_ifsc: string; requested_at: string; status: Status;
    submitted_by: number | null; submitted_by_name: string | null; imported: boolean; invoice_number: string; vendor_id: string; po_id: string | null; quantity: number;
    unit_price: number; invoice_amount: number; invoice_date: string; due_date: string; vendor_name: string; category: string; registered_at: string; kyc_verified: boolean;
  };
  assessment: null | {
    risk_score: number; decision: Decision; rule_points: number; fraud_points: number; unusual_points: number; model_version: string | null; low_confidence: boolean;
    explanation: {
      summary: string; evidence: string[]; not_checked: string[];
      fraud?: { probability: number; raises: Push[]; lowers: Push[] }; unusual?: { score: number; because: string[] };
    };
  };
  bill: null | { document_id: number; filename: string }; transfer: null | { transfer_id: string; paid_at: string };
  contacts: Contact[]; purchase_order: Order | null; bank_accounts: Account[]; audit: AuditEntry[];
  history: { payment_id: string; amount: number; requested_at: string; status: Status }[];
  factors?: { rule: string; points: number; minimum_decision: Decision | null; reason: string }[];
  checks?: Check[]; policy?: Policy;
  reviews?: { review_id: number; username: string; decision: "APPROVE" | "REJECT"; comments: string; reviewed_at: string }[];
};
export type Read = { value: string | number | null; status: "good" | "check" | "missing"; note: string };
export type Bill = { document_id: number; filename: string; how: "text" | "ocr"; fields: Record<string, Read>; already_used_for: string[] };
export type Bank = {
  balance: number; paid: number; total: number;
  transfers: { transfer_id: string; payment_id: string; vendor_name: string; account_number: string; ifsc: string; amount: number; paid_at: string; username: string | null }[];
  refused: { audit_id: number; payment_id: string; actor: string; details: { reason: string }; created_at: string }[];
};
type Result = { score: number; decision: Decision };
export type Simulation = { before: Result; after: Result; diff: { score_change: number; settled: string[]; new: string[] } };
export type Outcome = {
  payments: number; approved: number; held: number; blocked: number;
  fraud_stopped?: number; fraud_missed?: number; honest_delayed?: number; fraud_money_missed?: number;
};
export type Replay = { old: Outcome; new: Outcome; stricter: string[]; looser: string[]; outcomes_known: number };
export type Vendor = { vendor_id: string; vendor_name: string; category: string; registered_at: string; kyc_verified: boolean; waiting: number };
export type VendorDetails = Vendor & { registered_at: string; kyc_verified: boolean; contacts: { contact_id: string; channel: "PHONE" | "EMAIL"; value: string; added_at: string; verified_at: string | null }[]; bank_accounts: Account[]; purchase_orders: Order[] };
export type Suggestion = { field: string; required: boolean; status: "confident" | "review" | "missing"; column: string | null; example: string | null };
export type ImportResult = {
  accepted: number; rejected: number; reject_reasons: Record<string, number>; decisions: Partial<Record<Decision, number>>;
  checks: { check: string; can_run: boolean; reason: string }[];
  items: { id: string; vendor_id: string; amount: number; score: number; decision: Decision; reasons: string[] }[];
};

const KEY = "aegispay-token";                              // sessionStorage: closing the tab forgets the login
export const token = { get: () => sessionStorage.getItem(KEY), set: (t: string) => sessionStorage.setItem(KEY, t), clear: () => sessionStorage.removeItem(KEY) };

export async function api<T>(path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/api" + path, {
      method: body === undefined ? "GET" : "POST",
      headers: { "Content-Type": body instanceof Blob ? "application/octet-stream" : "application/json", Authorization: "Bearer " + (token.get() ?? "") },
      body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw new Error("The server is not answering. Check that the backend is running.");
  }
  if (r.ok && r.headers.get("Content-Type")?.startsWith("image/")) return (await r.blob()) as T;
  const data = await r.json().catch(() => null);
  if (r.ok) {
    if (body !== undefined && path !== "/login") window.dispatchEvent(new Event("changed"));   // the counts in the sidebar may differ now
    return data as T;
  }
  if (r.status === 401 && path !== "/login" && token.get()) {
    token.clear();
    window.dispatchEvent(new Event("logged-out"));
  }
  const d = data?.detail;                                  // a sentence, or a list of wrong fields
  throw new Error(typeof d === "string" ? d : Array.isArray(d)
    ? d.map((e) => e.type === "value_error" ? String(e.msg).replace("Value error, ", "").replace(/\.$/, "") : `${String(e.loc?.at(-1) ?? "").replaceAll("_", " ")}: ${e.msg}`).join(". ")
    : `The server had a problem (${r.status}).`);
}
