/** Mirrors app/estimating and app/fabrication. Amounts and measurements are
 * exact decimal strings: format them for display, never recalculate them. */

export type ShapeType = "rectangle" | "l_shape" | "u_shape" | "polygon" | "circle" | "ellipse";
export type Unit = "mm" | "cm" | "m";

export interface TakeoffSpec {
  unit?: Unit;
  materials: Array<Record<string, unknown>>;
  pieces: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface TakeoffMaterial {
  key: string;
  name: string;
  finish: string | null;
  thickness_mm: string;
  slab_size_mm: string[];
  waste_percent: string;
  material_area_m2: string;
  gross_area_m2: string;
  estimated_slabs: number | null;
}

export interface TakeoffResult {
  notice: string;
  warnings: string[];
  fabrication_ready: false;
  totals: {
    finished_area_m2: string;
    material_area_m2: string;
    gross_area_m2: string;
    waste_allowance_m2: string;
    estimated_slabs: number | null;
  };
  fabrication: {
    edges_lm: Record<string, string>;
    mitre_lm: string;
    joint_lm: string;
    drain_groove_lm: string;
    cutout_polish_lm: string;
    cutouts: Record<string, number>;
  };
  materials: TakeoffMaterial[];
  pieces: Array<{ key: string; label: string; quantity: number; finished_area_m2: string; edge_lm: string; working: string }>;
}

export interface CostLineIn {
  category: string;
  description: string;
  quantity: string;
  unit: string;
  unit_cost: string | null;
}

export interface PricingIn {
  costs: CostLineIn[];
  selling_price: string | null;
  charges: Array<{ description: string; amount: string }>;
  discount_percent: string;
  discount_fixed: string;
  vat_rate: string;
  stages: Array<{ label: string; due: string | null; percent: string | null; amount: string | null }>;
}

export interface Costing {
  customer: {
    subtotal: string | null;
    discount: string | null;
    net: string | null;
    vat: string | null;
    total: string | null;
    stages: Array<{ label: string; due: string | null; percent: string | null; net: string; vat: string; total: string }>;
  };
  internal: {
    costs_complete: boolean;
    missing_costs: string[];
    known_cost: string;
    total_cost: string | null;
    gross_profit: string | null;
    margin_percent: string | null;
  };
}

export interface StoneEstimate {
  id: string;
  quote_id: string;
  version: number;
  spec: TakeoffSpec;
  takeoff: TakeoffResult;
  pricing: PricingIn;
  costing: Costing;
  created_at: string;
}

export interface DrawingDecision {
  party: "customer" | "contractor";
  decision: "approved" | "rejected";
  decided_by_name: string;
  evidence: string | null;
  created_at: string;
}

export interface DrawingRevision {
  id: string;
  number: number;
  status: string;
  spec: TakeoffSpec | null;
  takeoff: TakeoffResult | null;
  change_summary: string | null;
  internal_notes: string | null;
  original_filename: string | null;
  impact: {
    basis?: string;
    known?: boolean;
    quantities_changed?: boolean;
    estimated_material_cost_change?: string | null;
    changes?: Array<Record<string, unknown>>;
  } | null;
  review_status: string;
  review_outcome: string | null;
  review_note: string | null;
  created_at: string;
  decisions: DrawingDecision[];
}

export interface RevisionComparison {
  changes: Array<{ quantity: string; before: string | number | null; after: string | number | null }>;
  pieces_added: string[];
  pieces_removed: string[];
  pieces_changed: string[];
  quantities_changed: boolean;
}

export interface ProjectDrawing {
  id: string;
  title: string;
  readiness: { production_revision: number | null; pending_revision: number | null; ready: boolean; blockers: string[] };
  revisions: DrawingRevision[];
}

export interface FabricationReadiness {
  ready: boolean;
  blockers: string[];
}

export interface Slab {
  id: string;
  reference: string;
  material_name: string;
  finish: string | null;
  thickness_mm: string;
  length_mm: string;
  width_mm: string;
  area_m2: string;
  location: string | null;
  supplier_name: string | null;
  unit_cost: string | null;
  status: "available" | "reserved" | "consumed" | "damaged";
  is_remnant: boolean;
  project_id: string | null;
}

export interface SlabReconciliation {
  basis: string;
  materials: Array<{
    material: string;
    estimated_slabs: number | null;
    reserved_slabs: number;
    consumed_slabs: number;
    used_area_m2: string;
    remnant_area_m2: string;
    waste_area_m2: string;
    estimated_waste_percent: string | null;
    actual_waste_percent: string | null;
    slab_variance: number | null;
  }>;
}

export interface SupplierQuote {
  id: string;
  supplier_name: string;
  reference: string | null;
  valid_until: string | null;
  lead_time_days: number | null;
  currency: string;
  delivery_charge: string;
  status: string;
  purchase_order_id: string | null;
  net: string;
  vat: string;
  total: string;
  issues: string[];
  comparable: boolean;
}

export interface SupplierQuoteComparison {
  currency: string;
  open_requirements: number;
  quotes: SupplierQuote[];
  lowest_comparable_id: string | null;
}
