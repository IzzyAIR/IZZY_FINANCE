// Типы ответов API (docs/api.md). Даты — строки 'YYYY-MM-DD', суммы — целые сумы.
export type ISODate = string;

/** monthly — трата раз в месяц: прогноз месяца берёт по ней план, а не темп */
export interface Category { key: string; name: string; emoji: string; plan: number; aliases: string; monthly: boolean }
export interface CategorySpend { key: string; name: string; emoji: string; plan: number; spent: number }
export interface CategoryBalance extends CategorySpend { expected: number; rest: number; over: number }

export interface MonthSummary {
  key: string; label: string; start: ISODate; end: ISODate; days: number; day: number;
  spent: number; plan: number; forecast: number | null; categories: CategorySpend[];
}

export interface FactRest { fact: number; rest: number; total: number }
export interface Balance {
  state: 'past' | 'current' | 'future'; plan_spend: number; categories: CategoryBalance[];
  income: FactRest; expenses: FactRest; obligations: FactRest;
  carry: number; net: number; real: number; expected: number;
  /** свободно из пришедших: real − ещё не оплаченные платежи месяца */
  free_now: number;
}

/** Свободно до конца финансового месяца: carry + income − spent − paid − due = free */
export interface Period {
  start: ISODate; end: ISODate; days_left: number; carry: number;
  income: number; received: number; waiting: number; spent: number; paid: number; due: number; free: number;
}

export interface Obligation {
  id: number; due_on: ISODate; title: string; kind: string; direction: 'in' | 'out';
  amount: number; currency: 'UZS' | 'USD'; uzs: number; goal: string | null; note: string;
  done_on: ISODate | null; done_uzs: number | null; overdue: boolean;
}

export interface Goal {
  key: string; name: string; emoji: string; kind: 'save' | 'debts';
  target: number; current: number; deadline: ISODate | null; hint: string;
}

export type Method = 'card' | 'cash' | 'transfer';
export interface Expense {
  id: number; spent_on: ISODate; amount: number; category: string; method: Method; note: string;
  created_at: string; category_name: string; emoji: string;
}

export type IncomeKind = 'salary' | 'side' | 'gift' | 'refund' | 'other';
export interface Income {
  id: number; received_on: ISODate; amount: number; kind: IncomeKind; payday: ISODate | null; note: string; created_at: string;
}

export interface Dashboard {
  today: ISODate; rate: number;
  month: MonthSummary; balance: Balance; paydays: Payday[]; period: Period;
  today_spent: number; today_count: number;
  obligations: Obligation[]; goals: Goal[];
  daily: { date: ISODate; total: number; count: number }[];
  tracking: { start: ISODate; end: ISODate; days_logged: number; days_elapsed: number; days_total: number };
  recent: Expense[]; categories: Category[];
  settings: { usd_rate: string; salary_main: string; salary_mid: string; tracking_start: string; opening_balance: string | null };
  me?: { role: 'owner' | 'viewer'; expires_at: string | null };
}

// GET /api/flow?month=YYYY-MM — финансовый месяц целиком
export interface Payday { payday: ISODate; expected: number; received: Income | null }
export interface Flow {
  month: string; label: string; start: ISODate; end: ISODate;
  paydays: Payday[]; incomes: Income[]; expenses: Expense[]; obligations: Obligation[];
  totals: { in: number; expenses: number; obligations: number; net: number };
  balance: Balance;
}

// GET /api/access (владелец)
export interface Member { user_id: number; name: string; username: string; role: 'viewer'; added_at: string; expires_at: string | null; expired: boolean }
export interface Invite { code: string; created_at: string; expires_at: string; access_days: number | null; link: string }
export interface AccessState { members: Member[]; invites: Invite[]; show_notes: boolean }
