/** Mirrors app/financials/position.py, alerts.py and overview.py. `null` means
 * "not known" and must be shown as unknown, never as zero. */

export type Amount = string | null;
export interface Price { net: Amount; vat: Amount; total: Amount }
export interface Profit { profit: Amount; margin_percent: string | null }

export interface FinanceAlert {
  code: string;
  severity: "high" | "medium" | "low";
  title: string;
  project_id: string | null;
  project: string | null;
  currency: string;
  trigger: string;
  calculation: string;
  records: Array<{ type: string; id: string; label: string; amount?: string | null }>;
  missing: string[];
  action: string;
}

export interface LedgerInvoice {
  id: string | null;
  /** Set for a whole-quote invoice, which has no id of its own and is paid through its quote. */
  quote_id?: string | null;
  number: string;
  description?: string;
  supplier?: string;
  due_date: string | null;
  net: string;
  vat: string;
  total: string;
  credited: string;
  paid: string;
  balance: string;
  overdue: boolean;
}

export interface ProjectPosition {
  project_id: string;
  currency: string;
  contract: { original: Price | null; variations: Price; variation_count: number; revised: Price | null };
  sales: Record<"invoiced_net" | "invoiced_total" | "received" | "outstanding" | "owed_to_customer" | "overdue" | "still_to_invoice", Amount>;
  costs: Record<"estimated" | "budgeted" | "committed" | "incurred" | "paid" | "owed_to_suppliers" | "forecast" | "remaining" | "variance", Amount> & {
    categories: Array<{ category: string; estimated: Amount; committed: Amount; incurred: Amount; forecast: Amount; variance: Amount }>;
  };
  profit: { estimated: Profit; forecast: Profit; to_date: Profit };
  cash: { received: string; paid: string; net: string };
  complete: boolean;
  missing: string[];
  invoices: LedgerInvoice[];
  cost_lines: Array<{ source: string; id: string; reference: string; category: string }>;
  drafts: Array<{ id: string; description: string; net: string; vat: string; total: string }>;
  credit_notes: Array<{ id: string; number: string; total: string }>;
  supplier_invoices: LedgerInvoice[];
  payments: Array<{ id: string; direction: "in" | "out"; kind: "payment" | "refund"; amount: string; paid_on: string; method: string | null }>;
  stages: Array<{ index: number; label: string; due: string | null; total: string; invoiced: boolean }>;
  variations: Array<{ id: string; reference: string; title: string; total: string; invoiced: boolean }>;
  alerts: FinanceAlert[];
}

export interface FinanceTotals {
  currency: string;
  projects: number;
  incomplete_projects: number;
  contract_net: Amount;
  invoiced_total: Amount;
  received: Amount;
  outstanding: Amount;
  overdue: Amount;
  still_to_invoice: Amount;
  estimated_cost: Amount;
  committed_cost: Amount;
  incurred_cost: Amount;
  forecast_cost: Amount;
  owed_to_suppliers: Amount;
  forecast_profit: Amount;
  /** How many jobs have no known value for a figure, so are left out of it. */
  unknown: Record<string, number>;
}

export interface FinanceProject extends Omit<FinanceTotals, "projects" | "incomplete_projects" | "unknown"> {
  project_id: string;
  project: string;
  customer_id: string | null;
  customer: string | null;
  forecast_margin_percent: string | null;
  complete: boolean;
  missing: string[];
}

export interface FinanceOverview {
  as_of: string;
  totals: FinanceTotals[];
  projects: FinanceProject[];
  months: Array<{ currency: string; month: string; invoiced_net: string; received: string; supplier_invoices_net: string; paid: string }>;
  suppliers: Array<{ currency: string; supplier: string; committed_net: string; owed: string }>;
  cash_forecast: Record<string, {
    weeks: Array<{ from: string; in: string; out: string; cumulative: string }>;
    overdue_in: string; overdue_out: string; undated_in: string; undated_out: string; lowest: string;
  }>;
  alerts: FinanceAlert[];
  notice: string;
}
