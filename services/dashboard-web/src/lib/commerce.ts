import { request } from "./api";

export interface Page<T> {
  rows: T[];
  total: number;
  page: number;
  pages: number;
}
export interface Line {
  id: string;
  item: { id: string; title: string; price: number };
  quantity: number;
  fulfilled: number;
  delivered: number;
  canceled: number;
  returned: number;
}
export interface Checkout {
  id: string;
  status: string;
  line_items: Line[];
  totals: { type: string; amount: number }[];
  messages: { content: string }[];
  buyer: { email: string } | null;
  fulfillment: { method: string; address?: string } | null;
  channel: "storefront" | "ucp";
  order?: { id: string };
  expires_at: string;
}
export interface Impact {
  since: string;
  horizon_days: number;
  margin_gained: { estimated: string; decisions: number; observed_decisions: number; observed_gross_profit_24h: string; basis: string };
  procurement: { purchase_orders: number; units: number; committed: string; gross_profit_protected: string; basis: string };
  passed_to_customers: { markdowns: string; deal_discounts: string; deals: number; total: string; basis: string };
  net: string;
  sales: { revenue: string; gross_profit: string; units: number; orders: number };
  series: { day: string; margin: string; customers: string; procurement: string }[];
  decisions: { product_id: string; name: string; from: string; to: string; status: string; reason_tag: string; decided_at: string; forecast_daily: number; estimated_value: string; observed: { units: number; revenue: string; gross_profit: string } | null }[];
  deals: { decision_id: string; decided_by: string | null; units: number; discount: string; at: string }[];
  purchase_orders: { po_id: string; status: string; units: number; cost: string; gross_profit_protected: string; at: string }[];
}
export interface Platform {
  demo_mode: boolean;
  cache: string;
  ingest: { workers: number; queued: number; handled: number; failed: number; busy_seconds: number };
  outbox_pending: number;
  broker_connected: boolean;
  metrics_path: string;
  grafana_url: string;
}
export interface LoadResult {
  http: { requests: number; concurrency: number; seconds: number; per_second: number | null; p50_ms: number | null; p95_ms: number | null; max_ms: number | null; mean_ms: number | null; statuses: Record<string, number>; cache: string };
  ingest: { messages: number; handled?: number; failed?: number; seconds: number; peak_queue: number; per_second: number | null; workers?: number };
  note: string;
}
export interface Wallet {
  balance_minor: number;
  currency: string;
  demo: boolean;
  entries: { kind: string; amount_minor: number; memo: string; created_at: string }[];
}
export interface Order {
  payment?: { status: string; method: string; amount: number; wallet_balance_minor?: number };
  adjustments?: { id: string; description: string; totals: {type: string; amount: number}[] }[];
  id: string;
  status: string;
  line_items: Line[];
  totals: { type: string; amount: number }[];
  buyer: { email: string };
  fulfillment: {
    method: string;
    address?: string;
    events: { id: string; type: string; tracking_number?: string }[];
  };
}
export interface OrderRow {
  order_id: string;
  status: string;
  channel: string;
  payload: Order;
  created_at: string;
}
export interface Product {
  product_id: string;
  name: string;
  online: boolean;
  description: string;
  online_price: string | null;
  images: string[];
  supplier_id: string | null;
  stock_on_hand: number | null;
  unit_cost: string;
  current_price: string | null;
}
export interface Supplier {
  supplier_id: string;
  name: string;
  lead_time_days: number;
}
export interface POLine {
  product_id: string;
  quantity: number;
  received: number;
  unit_cost: string;
}
export interface Purchase {
  po_id: string;
  status: string;
  supplier_id: string;
  supplier_order_id: string | null;
  lines: POLine[];
  created_at: string;
}
export interface Market {
  product_id: string;
  competitor_min: string;
  competitor_median: string;
  last_observed: string;
  observations: number;
}
export interface Movement {
  movement_id: string;
  product_id: string;
  type: string;
  quantity: number;
  note: string;
  created_at: string;
}
export interface Ledger {
  entry_id: string;
  type: string;
  amount: string;
  cogs: string;
  product_id: string | null;
  memo: string;
  created_at: string;
}
export interface Summary {
  revenue: string;
  cogs: string;
  gross_profit: string;
  refunds: string;
  purchases: string;
  margin_pct: number | null;
  units: number;
  orders: number;
  basis: string;
  groups: { label: string; revenue: string; cogs: string; purchases: string }[];
}
export interface Run {
  run_id: string;
  status: string;
  summary: string;
  created_at: string;
  steps: { name: string; status: string; summary?: string }[];
}
export interface Settings {
  commerce_enabled: boolean;
  nightly_enabled: boolean;
  price_delivery_mode: "immediate" | "daily";
  nightly_run_time: string;
  shelf_update_time: string;
  shipping_minor: number;
  tax_bps: number;
  timezone?: string;
}
export interface Policy {
  purchase_order: { mode: "ask" | "auto"; auto_max_total: string };
  deal: {
    mode: "ask" | "auto";
    min_margin_pct: string | number;
    max_discount_pct: string | number;
    min_quantity: number;
  };
  listing: { mode: "ask" | "auto" };
}
export interface Decision {
  decision_id: string;
  kind: "price" | "purchase_order" | "deal" | "listing";
  status: string;
  subject: Record<string, string>;
  proposal: Record<string, unknown>;
  /** Price decisions carry the pricing worker's additive explanation: base_value
   *  plus every shap contribution equals the proposed price (contracts/explain).
   *  Other kinds carry a summary and, sometimes, named factors. */
  explanation: {
    summary?: string;
    base_value?: string | number | null;
    shap?: { feature: string; value: number | string }[];
    metadata?: Record<string, unknown>;
    factors?: { name: string; value?: string | number; effect?: string }[];
  } | null;
  verdict: { reason?: string; actor: string; at?: string; tags?: string[]; final_price?: string | null } | null;
  expires_at: string;
  created_at?: string;
  run_id?: string | null;
  agent_version?: string | null;
}
export interface BulkApproval {
  approved: string[];
  skipped: { product_id: string; reason: string }[];
  count: number;
}
export interface CatalogProduct {
  id: string;
  title: string;
  description: { plain: string };
  media?: { type: string; url: string }[];
  variants: {
    price: { amount: number; currency: string };
    availability: { available: boolean };
  }[];
}
export interface Offer {
  offer_id: string;
  status: string;
  decision_id: string;
  payload: {
    line_items: {
      id: string;
      quantity: number;
      unit_price: { amount: number; currency: string };
    }[];
    counter: {
      line_items: {
        id: string;
        quantity: number;
        unit_price: { amount: number; currency: string };
      }[];
    } | null;
    response_note: string;
  };
}

export const get = <T>(path: string) => request<T>(path);
export const mutate = <T>(path: string, body: unknown = {}, method = "POST") =>
  request<T>(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": crypto.randomUUID(),
    },
    body: JSON.stringify(body),
  });
function token() {
  let value = sessionStorage.getItem("shelfiq-buyer");
  if (!value) {
    value = crypto.randomUUID() + crypto.randomUUID();
    sessionStorage.setItem("shelfiq-buyer", value);
  }
  return value;
}
export const shop = <T>(
  path: string,
  body?: unknown,
  method = body === undefined ? "GET" : "POST",
) =>
  request<T>(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token()}`,
      "Idempotency-Key": crypto.randomUUID(),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
export const usd = (minor: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(
    minor / 100,
  );
export const when = (value: string) => new Date(value).toLocaleString();
