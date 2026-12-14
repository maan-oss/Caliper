"""Proves every task is solvable through the browser UI alone.

For each task: run the reference solver against a scratch copy to record its tool calls, then perform each
write action by clicking and typing in the real UI (Playwright + Chrome), then grade the server's state.

  python tests/ui_replay.py [seeds] [families]
"""
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from playwright.sync_api import sync_playwright  # noqa: E402

from caliper.env import CaliperEnv  # noqa: E402
from caliper.tasks import FAMILIES  # noqa: E402
from caliper.ui_server import serve  # noqa: E402
from caliper.world import clone  # noqa: E402

READ_ONLY = {"get_policy_handbook", "search_customers", "get_customer", "list_technicians", "get_schedule", "list_jobs",
             "get_job", "list_services", "list_quotes", "get_quote", "list_invoices", "get_invoice", "list_inventory",
             "list_emails", "list_purchase_orders", "finish",
             "list_staff", "list_channels", "read_channel", "list_events", "list_leads", "get_lead", "list_contracts",
             "get_contract", "list_documents", "read_document", "list_suppliers", "list_accounts", "list_bills", "get_bill",
             "get_bank_account", "list_bank_transactions", "list_employees", "list_timesheets", "list_pay_records", "run_sql",
             "get_trial_balance", "get_profit_and_loss", "get_balance_sheet", "get_account_transactions", "list_journals",
             "get_journal", "list_fixed_assets", "get_bank_statement", "list_periods"}


def record_oracle(task):
    env = CaliperEnv(clone(task.state))
    calls = []
    real = env.call

    def rec(name, args):
        calls.append((name, dict(args)))
        return real(name, args)

    env.call = rec
    task.oracle(env)
    return calls


class UI:
    def __init__(self, page, base, sess):
        self.p, self.base, self.sess = page, base, sess

    def go(self, h):
        self.p.goto(self.base + "about:blank") if False else None
        self.p.goto(f"{self.base}/#/{h}")
        self.p.wait_for_timeout(120)
        self.p.evaluate("route()")  # same-hash navigations don't fire hashchange; force a fresh render
        self.p.wait_for_timeout(180)

    def done(self):
        self.p.wait_for_selector(".scrim", state="detached", timeout=5000)
        self.p.wait_for_timeout(150)

    def st(self):
        return self.sess.env.st

    # ---- actions
    def read_email(self, email_id):
        self.go("inbox")
        self.p.click(f'.mitem[data-id="{email_id}"]')
        self.p.wait_for_timeout(250)

    def send_email(self, to, subject, body):
        self.go("inbox")
        self.p.click("#compose")
        self.p.fill("#m_to", to)
        self.p.fill("#m_subject", subject)
        self.p.fill("#m_body", body)
        self.p.click("#m_send")
        self.done()

    def update_service_price(self, service_code, new_price):
        self.go("pricebook")
        self.p.fill(f'[data-price="{service_code}"]', str(new_price))
        self.p.click(f'[data-save="{service_code}"]')
        self.p.wait_for_selector(".toast")
        self.p.wait_for_timeout(200)

    def create_quote(self, customer_id, lines, discount_pct=0, notes=""):
        self.go("quotes")
        self.p.click("#nq")
        self.p.fill("#q_cust", customer_id)
        for k, l in enumerate(lines):
            if k:
                self.p.click("#q_add")
            row = self.p.locator("#q_lines .ln").nth(k)
            row.locator(".q_svc").select_option(l["service_code"])
            row.locator(".q_qty").fill(str(l["qty"]))
        self.p.fill("#q_disc", str(discount_pct))
        if notes:
            self.p.fill("#q_notes", notes)
        self.p.click("#q_go")
        self.p.wait_for_selector("#qs")  # quote opens after creation
        self.p.click(".scrim [data-close]")
        self.done()

    def set_quote_status(self, quote_id, status):
        self.go("quotes")
        self.p.click(f'tr[data-q="{quote_id}"]')
        self.p.select_option("#qs", status)
        self.p.click("#qs_go")
        self.done()

    def _open_job(self, job_id):
        j = self.st()["jobs"][job_id]
        self.go(f"schedule/{j['date']}")
        self.p.click(f'[data-job="{job_id}"]')
        self.p.wait_for_selector("#j_save")

    def update_job(self, job_id, tech_id=None, date=None, start_time=None, notes=None):
        self._open_job(job_id)
        if tech_id:
            self.p.select_option("#j_tech", tech_id)
        if date:
            self.p.fill("#j_date", date)
        if start_time:
            self.p.fill("#j_time", start_time)
        if notes is not None:
            self.p.fill("#j_notes", notes)
        self.p.click("#j_save")
        self.done()

    def cancel_job(self, job_id, reason):
        self._open_job(job_id)
        self.p.click("#j_cancel")
        self.p.fill("#c_reason", reason)
        self.p.click("#c_go")
        self.done()

    def create_job(self, customer_id, service_code, tech_id, date, start_time, price=None, notes=None,
                   callback_of=None, quote_id=None):
        self.go("jobs")
        self.p.click("#newjob")
        self.p.fill("#n_cust", customer_id)
        self.p.select_option("#n_svc", service_code)
        self.p.select_option("#n_tech", tech_id)
        self.p.fill("#n_date", date)
        self.p.fill("#n_time", start_time)
        if price is not None:
            self.p.fill("#n_price", str(price))
        if callback_of:
            self.p.fill("#n_cb", callback_of)
        if quote_id:
            self.p.fill("#n_q", quote_id)
        if notes:
            self.p.fill("#n_notes", notes)
        self.p.click("#n_go")
        self.done()

    def create_invoice(self, customer_id, lines, job_id=None, due_date=None):
        self.go("invoices")
        self.p.click("#ni")
        self.p.fill("#ni_c", customer_id)
        if job_id:
            self.p.fill("#ni_job", job_id)
        if due_date:
            self.p.fill("#ni_due", due_date)
        for k, l in enumerate(lines):
            if k:
                self.p.click("#ni_add")
            row = self.p.locator("#ni_lines .ln").nth(k)
            row.locator(".i_desc").fill(l["description"])
            row.locator(".i_amt").fill(str(l["amount"]))
        self.p.click("#ni_go")
        self.done()

    def _open_invoice(self, invoice_id):
        cid = self.st()["invoices"][invoice_id]["customer_id"]
        self.go(f"customers/{cid}/invoices")
        self.p.click(f'tr[data-inv="{invoice_id}"] td.mono')
        self.p.wait_for_selector("#iv_pay")

    def add_invoice_line(self, invoice_id, description, amount):
        self._open_invoice(invoice_id)
        self.p.click("#iv_line")
        self.p.fill("#s_d", description)
        self.p.fill("#s_a", str(amount))
        self.p.click("#s_go")
        self.done()

    def record_payment(self, invoice_id, amount, method, reference=""):
        self._open_invoice(invoice_id)
        self.p.click("#iv_pay")
        self.p.fill("#s_a", str(amount))
        self.p.select_option("#s_m", method)
        self.p.fill("#s_r", reference)
        self.p.click("#s_go")
        self.done()

    def reassign_record(self, record_type, record_id, new_customer_id):
        tbl = {"job": "jobs", "invoice": "invoices", "quote": "quotes"}[record_type]
        owner = self.st()[tbl][record_id]["customer_id"]
        self.go(f"customers/{owner}/{tbl}")
        self.p.click(f'[data-move="{record_type}:{record_id}"]')
        self.p.fill("#mv_c", new_customer_id)
        self.p.click("#mv_go")
        self.done()

    def update_customer(self, customer_id, fields):
        self.go(f"customers/{customer_id}")
        self.p.click("#c_edit")
        ids = {"email": "#e_email", "phone": "#e_phone", "address": "#e_address", "notes": "#e_notes"}
        boxes = {"active": "#e_active", "vip": "#e_vip", "pensioner": "#e_pens"}
        for k, v in fields.items():
            if k in ids:
                self.p.fill(ids[k], v)
            else:
                self.p.set_checked(boxes[k], bool(v))
        self.p.click("#e_go")
        self.done()

    def reserve_stock(self, item_id, qty, job_id):
        self.go("stock")
        self.p.click(f'[data-res="{item_id}"]')
        self.p.fill("#r_q", str(qty))
        self.p.fill("#r_j", job_id)
        self.p.click("#r_go")
        self.done()

    def create_purchase_order(self, item_id, qty):
        self.go("stock")
        self.p.click(f'[data-po="{item_id}"]')
        self.p.fill("#p_q", str(qty))
        self.p.click("#p_go")
        self.done()

    def record_leave(self, tech_id, date_from, date_to, leave_type, note=""):
        self.go("schedule")
        self.p.click("#leave")
        self.p.select_option("#lv_t", tech_id)
        self.p.fill("#lv_a", date_from)
        self.p.fill("#lv_b", date_to)
        self.p.select_option("#lv_y", leave_type)
        if note:
            self.p.fill("#lv_n", note)
        self.p.click("#lv_go")
        self.done()

    def adjust_stock(self, item_id, counted_on_hand, reason):
        self.go("stock")
        self.p.click(f'[data-cnt="{item_id}"]')
        self.p.fill("#a_n", str(counted_on_hand))
        self.p.select_option("#a_r", reason)
        self.p.click("#a_go")
        self.done()

    # ---- suite (v3) pages
    def post_message(self, channel, text, reply_to=None):
        self.go("chat/" + channel.replace("#", "%23"))
        if reply_to:
            self.p.click(f'[data-reply="{reply_to}"]', force=True)
            self.p.wait_for_selector(".replying")
        self.p.fill("#c_text", text)
        self.p.click("#c_send")
        self.p.wait_for_selector(".toast")
        self.p.wait_for_timeout(250)

    def create_event(self, title, date, start_time, duration_min, attendees, location="Office", notes=""):
        self.go("calendar")
        self.p.click("#ev_new")
        self.p.fill("#e_title", title)
        self.p.fill("#e_date", date)
        self.p.select_option("#e_time", start_time)
        self.p.select_option("#e_dur", str(duration_min))
        for a in attendees:
            self.p.check(f'[data-att="{a}"]')
        self.p.fill("#e_loc", location or "Office")
        self.p.click("#e_go")
        self.done()

    def create_customer(self, name, contact_name, email, phone, address, suburb, type="residential", pensioner=False):
        self.go("customers")
        self.p.click("#nc_open")
        for sel, val in (("#nc_name", name), ("#nc_contact", contact_name), ("#nc_email", email), ("#nc_phone", phone),
                         ("#nc_addr", address), ("#nc_sub", suburb)):
            self.p.fill(sel, val)
        self.p.select_option("#nc_type", type)
        self.p.set_checked("#nc_pens", bool(pensioner))
        self.p.click("#nc_go")
        self.done()

    def update_lead(self, lead_id, fields):
        self.go(f"leads/{lead_id}")
        self.p.wait_for_selector("#ld_save")
        if "status" in fields:
            self.p.select_option("#ld_status", fields["status"])
        if "customer_id" in fields:
            self.p.fill("#ld_cust", fields["customer_id"] or "")
        if "job_id" in fields:
            self.p.fill("#ld_job", fields["job_id"] or "")
        if "last_contact" in fields:
            self.p.fill("#ld_last", fields["last_contact"])
        if "notes" in fields:
            self.p.fill("#ld_notes", fields["notes"])
        self.p.click("#ld_save")
        self.done()

    def renew_contract(self, contract_id, new_price_per_visit):
        self.go(f"contracts/{contract_id}")
        self.p.click("#ct_renew")
        self.p.fill("#ct_price", f"{new_price_per_visit:.2f}")
        self.p.click("#ct_rgo")
        self.done()

    def end_contract(self, contract_id, reason):
        self.go(f"contracts/{contract_id}")
        self.p.click("#ct_end")
        self.p.fill("#ct_reason", reason)
        self.p.click("#ct_ego")
        self.done()

    def set_bill_status(self, bill_id, status, account_code=None, note=""):
        self.go(f"bills/{bill_id}")
        self.p.wait_for_selector("#bl_approve")
        if status == "approved":
            self.p.select_option("#bl_acct", account_code)
            self.p.click("#bl_approve")
        elif status == "on_hold":
            self.p.fill("#bl_note", note or "")
            self.p.click("#bl_hold")
        else:
            self.p.click("#bl_dup")
        self.done()

    def pay_bill(self, bill_id):
        self.go(f"bills/{bill_id}")
        self.p.click("#bl_pay")
        self.done()

    def code_transaction(self, transaction_id, account_code, note=""):
        t = self.st()["bank_transactions"][transaction_id]
        self._reconcile_month(t["date"][:7])
        if t["status"] != "unreconciled":
            self.p.click(f'[data-rchg="{transaction_id}"]')
        self.p.select_option(f'[data-racct="{transaction_id}"]', account_code)
        self.p.click(f'[data-rcode="{transaction_id}"]')
        self.p.wait_for_selector(".toast")
        self.p.wait_for_timeout(250)

    def _reconcile_month(self, month):
        self.go("reconcile")
        if self.p.input_value("#rc_m") != month:
            self.p.select_option("#rc_m", month)
            self.p.wait_for_timeout(400)

    # ---- books
    def post_journal(self, date, narration, lines, reverse_on=None):
        self.go("journals")
        self.p.click("#nj")
        self.p.fill("#nj_date", date)
        self.p.fill("#nj_nar", narration)
        for k, ln in enumerate(lines):
            if k >= 2:
                self.p.click("#nj_add")
            row = self.p.locator("#nj_lines .jl").nth(k)
            row.locator(".jl_a").select_option(ln["account_code"])
            if ln.get("debit"):
                row.locator(".jl_d").fill(f"{ln['debit']:.2f}")
            if ln.get("credit"):
                row.locator(".jl_c").fill(f"{ln['credit']:.2f}")
            if ln.get("description"):
                row.locator(".jl_desc").fill(ln["description"])
        if reverse_on:
            self.p.fill("#nj_rev", reverse_on)
        self.p.click("#nj_go")
        self.done()

    def reverse_journal(self, journal_id, date):
        self.go(f"journals/{journal_id}")
        self.p.wait_for_selector("#jr_go")
        self.p.fill("#jr_d", date)
        self.p.click("#jr_go")
        self.done()

    def record_bank_reconciliation(self, month, statement_balance, note=""):
        self._reconcile_month(month)
        self.p.fill("#rc_bal", f"{statement_balance:.2f}")
        if note:
            self.p.fill("#rc_note", note)
        self.p.click("#rc_go")
        self.p.wait_for_selector(".toast")
        self.p.wait_for_timeout(250)

    def lock_period(self, month):
        self.go("ledger")
        self.p.click("#lockgo")
        self.p.click("#lk_go")
        self.done()

    def record_bas(self, quarter_start, g1_total_sales, gst_on_sales_1a, gst_credits_1b, net_gst):
        self.go("gst")
        self.p.fill("#bas_q", quarter_start)
        for sel, val in (("#bas_g1", g1_total_sales), ("#bas_1a", gst_on_sales_1a), ("#bas_1b", gst_credits_1b),
                         ("#bas_net", net_gst)):
            self.p.fill(sel, f"{val:.2f}")
        self.p.click("#bas_go")
        self.p.wait_for_selector(".toast")
        self.p.wait_for_timeout(250)

    def set_timesheet_status(self, timesheet_id, status, note=""):
        self.go("payroll")
        if status == "approved":
            self.p.click(f'[data-appr="{timesheet_id}"]')
            self.p.wait_for_selector(".toast")
            self.p.wait_for_timeout(250)
            return
        self.p.click(f'[data-hold="{timesheet_id}"]')
        self.p.fill("#th_note", note or "")
        self.p.click("#th_go")
        self.done()

    def create_pay_record(self, employee_id, week_start, gross_pay, super_amount, ordinary_hours=None, overtime_hours=None,
                          weekend_hours=None, leave_hours=None):
        self.go("payroll")
        self.p.click(f'[data-pay="{employee_id}"]')
        for sel, val in (("#pr_ord", ordinary_hours), ("#pr_ot", overtime_hours), ("#pr_wk", weekend_hours),
                         ("#pr_lv", leave_hours)):
            if val is not None:
                self.p.fill(sel, str(val))
        self.p.fill("#pr_gross", f"{gross_pay:.2f}")
        self.p.fill("#pr_super", f"{super_amount:.2f}")
        self.p.click("#pr_go")
        self.done()

    def submit_answer(self, answer):
        self.sess.env.st["answers"].append(answer)  # question tasks answer in the agent's final message


def main():
    seeds = [int(s) for s in (sys.argv[1] if len(sys.argv) > 1 else "0").split(",")]
    fams = sys.argv[2].split(",") if len(sys.argv) > 2 else list(FAMILIES)
    port = 8830
    results = []
    with sync_playwright() as pw:
        chrome = "/usr/bin/google-chrome"
        b = pw.chromium.launch(executable_path=chrome if os.path.exists(chrome) else None, args=["--no-sandbox"])
        page = b.new_page(viewport={"width": 1440, "height": 900})
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        for fam in fams:
            for seed in seeds:
                port += 1
                srv, sess, tok = serve(fam, seed, port)
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                ui = UI(page, f"http://127.0.0.1:{port}", sess)
                page.goto(ui.base + "/")
                page.wait_for_timeout(400)
                calls = record_oracle(sess.task)
                n = 0
                try:
                    for name, args in calls:
                        if name in READ_ONLY:
                            continue
                        getattr(ui, name)(**args)
                        n += 1
                    g = sess.task.grade(sess.init, sess.env.st)
                except Exception as e:  # noqa: BLE001
                    g = {"score": 0.0, "checks": [{"check": "ui replay crashed", "ok": False, "detail": repr(e)[:300]}]}
                srv.shutdown()
                bad = [c for c in g["checks"] if not c["ok"]]
                results.append(g["score"])
                print(f"{sess.task.task_id:28s} ui_actions={n:3d} score={g['score']:.0f} {bad[:2] if bad else ''}", flush=True)
        b.close()
    print(f"\nUI replay: {int(sum(results))}/{len(results)} tasks solved through the browser UI; page errors: {errs[:3]}")


if __name__ == "__main__":
    main()
