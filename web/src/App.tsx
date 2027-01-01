import { useState, useEffect, useRef } from "react";
import {
  Mail,
  RefreshCw,
  Layers,
  FileText,
  ShoppingBag,
  History,
  Upload,
  Download,
  ChevronRight,
  ChevronLeft,
  Search,
  X,
  Check,
  Clock3,
  CircleCheck,
  TriangleAlert,
  Plus,
  Trash2,
  ArrowUpRight,
  Orbit,
  Mountain,
  Hexagon,
  Asterisk,
  Triangle,
  Sun,
  Bolt,
  Trees,
  Box,
  FileUp,
  SlidersHorizontal,
} from "lucide-react";
import "@fontsource-variable/inter";
type Order = { supplier: string; po: string; total: string; currency: string };
type PurchaseOrder = Order & {
  items?: Bill["items"];
  received: number[];
  receipts: { reference: string; quantities: number[]; at: string }[];
};
function outstanding(order: PurchaseOrder) {
  return order.items?.map((item, i) => item.quantity - order.received[i]) ?? [];
}
type Rules = {
  automatic: boolean;
  auto_below: string;
  manager_above: string;
  version: number;
};
type AlertMail = {
  state: "preview" | "pending" | "sent" | "failed" | "retrying";
  route: string;
  to?: string;
  subject?: string;
  body?: string;
};
type Bill = Order & {
  notification?: AlertMail;
  manager_required: boolean;
  posting?: { id: string | null; error: string | null; realm: string };
  id: number;
  number: string;
  issued: string;
  due: string;
  tax: string;
  email?: {
    sender: string;
    subject: string;
    received: string;
    filename: string;
  };
  source: string;
  version: number;
  status: string;
  issues: string[];
  match: string;
  items: { description: string; quantity: number; unit_price: string }[];
};
type Data = {
  rules: Rules;
  managerConfigured: boolean;
  invoices: Bill[];
  orders: PurchaseOrder[];
  events: {
    id: number;
    bill: number | null;
    action: string;
    number: string;
    at: string;
  }[];
  provider: string;
  quickbooks: null | {
    company: string | null;
    realm: string | null;
    expense: string;
    origin: string;
  };
  gmailLabel: string | null;
  gmail: null | {
    account: string;
    label: string;
    running: boolean;
    checked: string | null;
    error: string | null;
    failed: number;
  };
  demo: boolean;
};
const statuses = ["All invoices", "Needs review", "Ready", "Approved"];
const tabs = ["Invoices", "Purchase orders", "Activity"];
const colors = ["#6654eb", "#d47a0b", "#2871df", "#08966c"];
const amount = (b: Order) => {
  try {
    return b.total && Number.isFinite(+b.total)
      ? Number(b.total).toLocaleString("en-US", {
          style: "currency",
          currency: b.currency,
        })
      : "—";
  } catch {
    return b.total + " " + b.currency;
  }
};
const day = (s: string) =>
  /^\d{4}-\d\d-\d\d$/.test(s)
    ? new Date(s + "T12:00").toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
      })
    : "—";
async function api(path: string, init?: RequestInit) {
  const r = await fetch("/api/" + path, {
    ...init,
    headers: { ...init?.headers, "X-InvoiceFlow": "1" },
  });
  if (!r.ok) {
    const msg = (await r.json().catch(() => null))?.detail;
    throw Error(
      typeof msg === "string" ? msg : "Check the invoice fields and try again.",
    );
  }
  return r.json();
}
function Supplier({ name }: { name: string }) {
  const i = [
    "Northstar",
    "Vertex",
    "Orbit",
    "Forma",
    "Summit",
    "Layers",
    "Aperture",
    "Bolt",
    "Pine",
  ].indexOf(name.split(" ")[0]);
  const Logo =
    [Asterisk, Triangle, Orbit, Hexagon, Mountain, Layers, Sun, Bolt, Trees][
      i
    ] || Box;
  return (
    <span className="supplier">
      <i
        style={{
          color:
            [
              "#6050e9",
              "#212537",
              "#287af3",
              "#ef6242",
              "#01997c",
              "#8363ec",
              "#de8620",
              "#4864da",
              "#23974e",
            ][i] || "#64748b",
        }}
      >
        <Logo size={20} strokeWidth={2.6} />
      </i>
      {name || "Unknown supplier"}
    </span>
  );
}
function App() {
  const [data, set] = useState<Data>(),
    [tab, T] = useState(0),
    [filter, F] = useState(0),
    [query, Q] = useState(""),
    [page, P] = useState(0),
    [draft, D] = useState<Bill>(),
    [receiving, receive] = useState<PurchaseOrder>(),
    [reference, setReference] = useState(""),
    [quantities, setQuantities] = useState<string[]>([]),
    [upload, U] = useState(false),
    [rules, editRules] = useState<Rules>(),
    [managerPassword, setManagerPassword] = useState(""),
    [busy, B] = useState(false),
    [error, E] = useState(""),
    [sort, S] = useState("Newest first"),
    [notice, N] = useState("");
  const modal = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    api("dashboard")
      .then((next: Data) => {
        set(next);
        const id = new URLSearchParams(location.search).get("invoice");
        if (id) {
          const invoice = next.invoices.find((b) => String(b.id) === id);
          if (invoice) D(invoice);
          else N("Invoice not found");
          history.replaceState(null, "", location.pathname);
        }
      })
      .catch((e) => E(e.message));
  }, []);
  useEffect(() => {
    if (upload || draft || rules || receiving) modal.current?.showModal();
    else modal.current?.close();
  }, [upload, draft, rules, receiving]);
  useEffect(() => {
    if (notice) {
      const t = setTimeout(() => N(""), 3000);
      return () => clearTimeout(t);
    }
  }, [notice]);
  const qb = data?.quickbooks;
  const [qbError, setQbError] = useState(() =>
    new URLSearchParams(location.search).get("quickbooks") === "failed"
      ? "Connection failed. Check the US sandbox and expense account."
      : "",
  );
  async function changeBooks() {
    if (!qb) return;
    if (
      qb.company &&
      !confirm(
        "Disconnect this sandbox? Existing bills and posting history will stay in place.",
      )
    )
      return;
    change(true);
    try {
      const result = await api(
        "quickbooks/" + (qb.company ? "disconnect" : "connect"),
        { method: "POST" },
      );
      if (qb.company) location.replace("/");
      else location.assign(result.url);
    } catch (e) {
      setQbError((e as Error).message);
      change(false);
    }
  }
  const gmail = data?.gmail;
  const [syncError, setSyncError] = useState(() =>
    new URLSearchParams(location.search).get("gmail") === "failed"
      ? "Gmail authorization was cancelled or failed. Try connecting again."
      : "",
  );
  const [changing, change] = useState(false);
  async function changeMailbox(action: "connect" | "disconnect") {
    if (
      action === "disconnect" &&
      !confirm(
        "Stop Gmail sync and delete saved credentials? Imported invoices will stay in InvoiceFlow.",
      )
    )
      return;
    change(true);
    setSyncError("");
    try {
      const result = await api("gmail/" + action, { method: "POST" });
      if (action === "connect") location.assign(result.url);
      else location.replace("/");
    } catch (e) {
      setSyncError((e as Error).message);
      change(false);
    }
  }
  useEffect(() => {
    if (changing || !gmail || busy || draft || upload || rules) return;
    const controller = new AbortController();
    const timer = setTimeout(
      () => {
        api("dashboard", { signal: controller.signal })
          .then((next) => {
            set(next);
            setSyncError("");
          })
          .catch(() => {
            if (!controller.signal.aborted)
              setSyncError("Could not refresh Gmail status. Reload to retry.");
          });
      },
      gmail.running ? 2500 : 15000,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [gmail, busy, draft, upload, changing, rules]);
  async function syncMail() {
    if (!data || !gmail) return;
    setSyncError("");
    set({ ...data, gmail: { ...gmail, running: true } });
    try {
      await api("gmail/sync", { method: "POST" });
    } catch (e) {
      setSyncError((e as Error).message);
      set(data);
    }
  }
  const mail = data?.invoices.find((b) => b.id === draft?.id)?.notification;
  const waiting = data?.invoices.some(
    (b) =>
      b.notification?.state === "pending" ||
      b.notification?.state === "retrying",
  );
  useEffect(() => {
    if (!waiting || busy) return;
    const controller = new AbortController();
    const timer = setTimeout(
      () => {
        api("dashboard", { signal: controller.signal })
          .then(set)
          .catch(() => {
            if (!controller.signal.aborted)
              N("Refresh to check email delivery");
          });
      },
      data?.invoices.some((b) => b.notification?.state === "pending")
        ? 6000
        : 30000,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [data, waiting, busy]);
  async function retryEmail(id: number) {
    B(true);
    E("");
    try {
      await api("invoices/" + id + "/retry-email", { method: "POST" });
      set(await api("dashboard"));
    } catch (e) {
      E((e as Error).message);
    } finally {
      B(false);
    }
  }
  if (!data) return <main>{error || "Loading invoices…"}</main>;
  const { invoices, orders, events } = data;
  const filtered = invoices
    .filter(
      (b) =>
        (!filter || b.status === statuses[filter]) &&
        [b.supplier, b.number, b.po]
          .join(" ")
          .toLowerCase()
          .includes(query.toLowerCase()),
    )
    .sort((a, b) =>
      sort === "Highest amount"
        ? +b.total - +a.total
        : sort === "Due date"
          ? a.due.localeCompare(b.due)
          : b.id - a.id,
    );
  function reset(i = 0) {
    F(i);
    P(0);
    Q("");
    S("Newest first");
  }
  async function saveRules() {
    if (!rules) return;
    B(true);
    E("");
    try {
      await api("approval-rules", {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          "X-Manager-Password": encodeURIComponent(managerPassword),
        },
        body: JSON.stringify(rules),
      });
      set(await api("dashboard"));
      close();
      N("Approval rules updated");
    } catch (e) {
      E((e as Error).message);
    } finally {
      B(false);
      setManagerPassword("");
    }
  }
  async function recordReceipt() {
    if (!receiving) return;
    B(true);
    E("");
    try {
      await api("orders/" + encodeURIComponent(receiving.po) + "/receipts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reference, quantities: quantities.map(Number) }),
      });
      set(await api("dashboard"));
      close();
      N("Receipt recorded");
    } catch (e) {
      E((e as Error).message);
    } finally {
      B(false);
    }
  }
  function close() {
    receive(undefined);
    editRules(undefined);
    setManagerPassword("");
    U(false);
    D(undefined);
    E("");
  }
  async function run(
    action: () => Promise<number>,
    message: string,
    exit = false,
  ) {
    B(true);
    E("");
    try {
      const id = await action();
      const next: Data = await api("dashboard");
      set(next);
      close();
      reset();
      T(0);
      if (!exit) D(next.invoices.find((b) => b.id === id));
      else {
        const posted = next.invoices.find((b) => b.id === id)?.posting;
        N(
          posted?.error
            ? "Invoice approved · QuickBooks needs attention"
            : posted?.id
              ? "Invoice approved · Sandbox bill created"
              : message,
        );
      }
    } catch (e) {
      E((e as Error).message);
    } finally {
      B(false);
    }
  }
  function send(file: File) {
    const body = new FormData();
    body.append("file", file);
    run(() => api("invoices", { method: "POST", body }), "");
  }
  function save(approve: boolean) {
    if (draft)
      run(
        () =>
          api(
            "invoices/" +
              draft.id +
              "?version=" +
              draft.version +
              "&approve=" +
              approve,
            {
              method: "PUT",
              headers: {
                "Content-Type": "application/json",
                ...(approve && managerNeeded
                  ? {
                      "X-Manager-Password": encodeURIComponent(managerPassword),
                    }
                  : {}),
              },
              body: JSON.stringify(draft),
            },
          ),
        "Invoice approved",
        approve,
      );
  }
  function exportCsv() {
    const fields = [
      "supplier",
      "number",
      "issued",
      "due",
      "currency",
      "total",
      "po",
      "status",
    ] as const;
    const csv = [
      fields.join(","),
      ...filtered.map((b) =>
        fields
          .map(
            (k) =>
              '"' +
              String(b[k])
                .replace(/^([=+@\-\s])/, "'$1")
                .replaceAll('"', '""') +
              '"',
          )
          .join(","),
      ),
    ].join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = "invoices.csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 500);
  }
  const purchase =
    draft && orders.find((o) => o.po === draft.po.trim().toUpperCase());
  const remaining = receiving ? outstanding(receiving) : [];
  const canReceive =
    receiving &&
    remaining.some((n) => n > 0) &&
    !invoices.some((b) => b.po === receiving.po && b.status === "Approved");
  const locked = draft?.status === "Approved";
  const managerNeeded =
    draft &&
    !locked &&
    (draft.currency.trim().toUpperCase() !== "USD" ||
      Number(draft.total) > Number(data.rules.manager_above));
  const validRules =
    rules &&
    [rules.auto_below, rules.manager_above].every((value) =>
      /^[0-9]{1,10}(?:\.[0-9]{1,2})?$/.test(value),
    ) &&
    Number(rules.auto_below) > 0 &&
    Number(rules.manager_above) > 0 &&
    (!rules.automatic ||
      Number(rules.auto_below) <= Number(rules.manager_above));
  return (
    <>
      <header>
        <nav>
          <strong>
            <b>
              <Layers size={21} />
            </b>
            InvoiceFlow <small>AI</small>
          </strong>
          <section>
            {tabs.map((s, i) => {
              const Icon = [FileText, ShoppingBag, History][i];
              return (
                <button
                  key={s}
                  className={tab === i ? "active" : ""}
                  onClick={() => {
                    T(i);
                    reset();
                  }}
                >
                  <Icon />
                  {s}
                </button>
              );
            })}
          </section>
          <aside>
            {data.demo ? "Demo workspace" : "Workspace"}
            <i>GL</i>
          </aside>
        </nav>
      </header>
      <main>
        <div className="heading">
          <h1>{tabs[tab]}</h1>
          {!tab && (
            <div>
              <button
                aria-label="Approval rules"
                title="Approval rules"
                className="ruleButton"
                onClick={() => editRules(data.rules)}
              >
                <SlidersHorizontal />
                <span>Approval rules</span>
              </button>
              <button onClick={exportCsv}>
                <Download />
                Export
              </button>
              <button className="primary" onClick={() => U(true)}>
                <Upload />
                Upload invoice
              </button>
            </div>
          )}
        </div>
        {!tab ? (
          <>
            {qb && (
              <div className="mailbar">
                <strong>QuickBooks sandbox</strong>
                <span role="status">
                  {qbError ||
                    (qb.company
                      ? qb.company + " · Expense account " + qb.expense
                      : "Create bills on approval")}
                </span>
                {!qb.company && location.origin !== qb.origin ? (
                  <a href={qb.origin}>
                    Open connection page <ArrowUpRight />
                  </a>
                ) : (
                  <button disabled={changing} onClick={changeBooks}>
                    {qb.company
                      ? "Disconnect QuickBooks"
                      : "Connect QuickBooks"}
                  </button>
                )}
              </div>
            )}
            {!gmail && data.gmailLabel && (
              <div className="mailbar">
                <Mail />
                <strong>Gmail</strong>
                <span role="status">
                  {syncError ||
                    `Import all PDFs labeled “${data.gmailLabel}” every two minutes. ${data.provider === "openai" ? "PDFs go to OpenAI." : ""}`}
                </span>
                <button
                  disabled={changing}
                  onClick={() => changeMailbox("connect")}
                >
                  {changing ? "Connecting…" : "Connect Gmail"}
                </button>
              </div>
            )}
            {gmail && (
              <div className="mailbar">
                <Mail />
                <strong>
                  {gmail.account || "Gmail"} · {gmail.label}
                </strong>
                <span role="status">
                  {syncError ||
                    (gmail.running
                      ? "Checking for invoices…"
                      : gmail.error ||
                        (gmail.checked
                          ? "Last checked " +
                            new Date(gmail.checked).toLocaleString()
                          : "Waiting for first sync"))}
                  {!!gmail.failed && !gmail.running && (
                    <em>
                      {" "}
                      · {gmail.failed} message(s) need attention. Sync again to
                      retry.
                    </em>
                  )}
                </span>
                <button disabled={changing || gmail.running} onClick={syncMail}>
                  <RefreshCw />
                  Sync now
                </button>
                <button
                  disabled={changing}
                  onClick={() => changeMailbox("disconnect")}
                >
                  {changing ? "Disconnecting…" : "Disconnect"}
                </button>
              </div>
            )}
            <div className="cards">
              {statuses.map((s, i) => {
                const group = invoices.filter((b) => !i || b.status === s);
                const Icon = [FileText, TriangleAlert, Clock3, CircleCheck][i];
                const bars = Array.from(
                  { length: 14 },
                  (_, j) =>
                    group.filter(
                      (b) =>
                        b.issued ===
                        new Date(
                          Date.now() - (13 - j) * 86400000,
                        ).toLocaleDateString("sv-SE"),
                    ).length,
                );
                return (
                  <button
                    key={s}
                    style={{ color: colors[i] }}
                    onClick={() => reset(i)}
                  >
                    <span>
                      <i>
                        <Icon />
                      </i>
                      {i === 0
                        ? "Total invoices"
                        : i === 2
                          ? "Ready to approve"
                          : s}
                    </span>
                    <div>
                      <em>{group.length}</em>
                      <div
                        className="bars"
                        title="Invoice counts by issue date over the past 14 days"
                      >
                        {bars.map((n, j) => (
                          <u
                            key={j}
                            style={{
                              height: 4 + n * 13,
                              opacity: n ? 0.85 : 0.16,
                            }}
                          />
                        ))}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
            <article>
              <div className="tools">
                <section>
                  {statuses.map((s, i) => (
                    <button
                      key={s}
                      className={filter === i ? "active" : ""}
                      onClick={() => {
                        F(i);
                        P(0);
                      }}
                    >
                      {s}
                      <small>
                        {invoices.filter((b) => !i || b.status === s).length}
                      </small>
                    </button>
                  ))}
                </section>
                <div>
                  <label className="search">
                    <Search />
                    <input
                      value={query}
                      placeholder="Search invoices..."
                      onChange={(e) => {
                        Q(e.target.value);
                        P(0);
                      }}
                    />
                  </label>
                  <label className="sort" title={sort}>
                    <SlidersHorizontal />
                    <select
                      aria-label="Sort invoices"
                      value={sort}
                      onChange={(e) => {
                        S(e.target.value);
                        P(0);
                      }}
                    >
                      {["Newest first", "Highest amount", "Due date"].map(
                        (s) => (
                          <option key={s}>{s}</option>
                        ),
                      )}
                    </select>
                  </label>
                </div>
              </div>
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      {[
                        "Supplier",
                        "Invoice no.",
                        "Issue date",
                        "Due date",
                        "Amount",
                        "Status",
                        "",
                      ].map((s) => (
                        <th key={s}>{s}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {filtered.slice(page * 10, page * 10 + 10).map((b) => (
                      <tr key={b.id} onClick={() => D(b)}>
                        <td>
                          <button>
                            <Supplier name={b.supplier} />
                          </button>
                        </td>
                        <td>{b.number || "—"}</td>
                        <td>{day(b.issued)}</td>
                        <td>{day(b.due)}</td>
                        <td>
                          <strong>{amount(b)}</strong>
                        </td>
                        <td>
                          <span
                            className="pill"
                            style={{
                              color: colors[statuses.indexOf(b.status)],
                            }}
                          >
                            {b.status}
                          </span>
                          {b.manager_required && (
                            <small className="posting">Manager approval</small>
                          )}
                          {b.notification?.state === "failed" && (
                            <small className="posting">Email failed</small>
                          )}
                          {b.posting && (
                            <small className="posting">
                              {b.posting.id
                                ? "Bill #" + b.posting.id
                                : b.posting.error
                                  ? "QuickBooks issue"
                                  : "Posting pending"}
                            </small>
                          )}
                        </td>
                        <td>
                          <ChevronRight />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!filtered.length && <p>No matching invoices</p>}
              <footer>
                {filtered.length ? page * 10 + 1 : 0}–
                {Math.min(filtered.length, page * 10 + 10)} of {filtered.length}{" "}
                invoices
                <div>
                  <button disabled={!page} onClick={() => P(page - 1)}>
                    <ChevronLeft />
                  </button>
                  <button
                    disabled={page * 10 + 10 >= filtered.length}
                    onClick={() => P(page + 1)}
                  >
                    <ChevronRight />
                  </button>
                </div>
              </footer>
            </article>
          </>
        ) : tab === 1 ? (
          <article className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Supplier</th>
                  <th>Order</th>
                  <th>Amount</th>
                  <th>Received</th>
                  <th>Approved invoice</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.po}>
                    <td>
                      <Supplier name={o.supplier} />
                    </td>
                    <td>{o.po}</td>
                    <td>{amount(o)}</td>
                    <td>
                      <button
                        className="receiptButton"
                        onClick={() => {
                          receive(o);
                          setReference("");
                          setQuantities(outstanding(o).map(() => "0"));
                        }}
                      >
                        {o.items?.length
                          ? o.received.reduce((a, b) => a + b, 0) +
                            " of " +
                            o.items.reduce((a, b) => a + b.quantity, 0)
                          : "Missing order lines"}
                        <ChevronRight />
                      </button>
                    </td>
                    <td>
                      {invoices.find(
                        (b) => b.po === o.po && b.status === "Approved",
                      )?.number || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </article>
        ) : (
          <article>
            {events.map((e) =>
              e.bill === null ? (
                <div className="event skipped" key={e.id}>
                  <span>
                    {e.number} · {e.action}
                  </span>
                  <time>{new Date(e.at).toLocaleString()}</time>
                </div>
              ) : (
                <button
                  className="event"
                  key={e.id}
                  onClick={() => D(invoices.find((b) => b.id === e.bill))}
                >
                  {e.number} · {e.action}
                  <time>{new Date(e.at).toLocaleString()}</time>
                </button>
              ),
            )}
          </article>
        )}
      </main>
      {notice && <output>{notice}</output>}
      <dialog
        ref={modal}
        onCancel={(e) => {
          e.preventDefault();
          if (!busy) close();
        }}
      >
        <footer>
          <h2>
            {receiving
              ? "Goods receipts · " + receiving.po
              : rules
                ? "Approval rules"
                : upload
                  ? "Upload invoice"
                  : draft?.number || "Invoice details"}
          </h2>
          <button disabled={busy} aria-label="Close" onClick={close}>
            <X />
          </button>
        </footer>
        {receiving && (
          <>
            <fieldset disabled={busy} className="receiving">
              <strong>
                {receiving.supplier} · {amount(receiving)}
              </strong>
              {receiving.items?.length ? (
                receiving.items.map((item, i) => (
                  <div className="receiptLine" key={i}>
                    <span>
                      {item.description}
                      <br />
                      {receiving.received[i]} of {item.quantity} received ·{" "}
                      {receiving.currency} {item.unit_price} each
                    </span>
                    {canReceive && remaining[i] > 0 && (
                      <label>
                        Received now
                        <input
                          type="number"
                          min={0}
                          max={remaining[i]}
                          value={quantities[i]}
                          onChange={(e) =>
                            setQuantities(
                              quantities.map((v, n) =>
                                n === i ? e.target.value : v,
                              ),
                            )
                          }
                        />
                      </label>
                    )}
                  </div>
                ))
              ) : (
                <p>
                  Purchase order line items are required before recording a
                  delivery.
                </p>
              )}
              {canReceive && (
                <label>
                  Delivery reference
                  <input
                    maxLength={80}
                    value={reference}
                    onChange={(e) => setReference(e.target.value)}
                    placeholder="Packing slip or receipt number"
                  />
                </label>
              )}
              <h3>Delivery history</h3>
              {!receiving.receipts.length && (
                <span>No deliveries recorded</span>
              )}
              {receiving.receipts.map((r) => (
                <div className="receiptLine" key={r.reference}>
                  <span>
                    {r.reference} · {new Date(r.at).toLocaleDateString()}
                    <br />
                    {r.quantities
                      .map((n, i) =>
                        n ? receiving.items?.[i].description + " × " + n : "",
                      )
                      .filter(Boolean)
                      .join(", ")}
                  </span>
                </div>
              ))}
            </fieldset>
            {canReceive && (
              <footer>
                <button disabled={busy} onClick={close}>
                  Cancel
                </button>
                <button
                  className="primary"
                  onClick={recordReceipt}
                  disabled={
                    busy ||
                    !reference.trim() ||
                    !quantities.some((q) => Number(q) > 0) ||
                    quantities.some(
                      (q, i) => !/^\d+$/.test(q) || Number(q) > remaining[i],
                    )
                  }
                >
                  Record receipt
                </button>
              </footer>
            )}
          </>
        )}
        {rules && (
          <>
            <fieldset
              className="policy"
              disabled={busy || !data.managerConfigured}
            >
              <label className="automatic">
                <input
                  type="checkbox"
                  checked={rules.automatic}
                  onChange={(e) =>
                    editRules({ ...rules, automatic: e.target.checked })
                  }
                />
                Auto-approve new invoices
              </label>
              <div className="fields">
                <label>
                  Auto-approve below (USD)
                  <input
                    disabled={!rules.automatic}
                    inputMode="decimal"
                    value={rules.auto_below}
                    onChange={(e) =>
                      editRules({ ...rules, auto_below: e.target.value })
                    }
                  />
                </label>
                <label>
                  Manager above (USD)
                  <input
                    inputMode="decimal"
                    value={rules.manager_above}
                    onChange={(e) =>
                      editRules({ ...rules, manager_above: e.target.value })
                    }
                  />
                </label>
              </div>
              {validRules ? (
                <p>
                  {rules.automatic && data.managerConfigured
                    ? "New uploads and Gmail imports under $" +
                      rules.auto_below +
                      " are approved automatically. "
                    : ""}
                  A manager approves amounts over ${rules.manager_above} and all
                  non-USD invoices. Other invoices require manual approval.
                </p>
              ) : (
                <p role="alert">
                  Use positive amounts with up to two decimals. The automatic
                  limit cannot exceed the manager limit.
                </p>
              )}
              <p>
                All checks must pass, including a matching, unused purchase
                order.{" "}
                {qb?.company && "Approvals create QuickBooks sandbox bills."}
              </p>
              {data.managerConfigured ? (
                <label>
                  Manager password
                  <input
                    type="password"
                    autoComplete="off"
                    value={managerPassword}
                    onChange={(e) => setManagerPassword(e.target.value)}
                  />
                </label>
              ) : (
                <p>
                  Auto-approval is inactive. Set INVOICEFLOW_MANAGER_PASSWORD
                  and restart to edit these rules or approve as a manager.
                </p>
              )}
            </fieldset>
            <footer>
              <button onClick={close} disabled={busy}>
                Cancel
              </button>
              <button
                className="primary"
                disabled={
                  busy ||
                  !data.managerConfigured ||
                  !validRules ||
                  !managerPassword
                }
                onClick={saveRules}
              >
                Save rules
              </button>
            </footer>
          </>
        )}
        {upload && (
          <div className="upload">
            <label
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (!busy && e.dataTransfer.files[0])
                  send(e.dataTransfer.files[0]);
              }}
            >
              <FileUp size={32} />
              {busy
                ? "Extracting invoice…"
                : "Drop a PDF here or click to browse"}
              <span>Up to 8 MB</span>
              <input
                type="file"
                disabled={busy}
                hidden
                accept="application/pdf"
                onChange={(e) => {
                  if (e.target.files?.length) send(e.target.files[0]);
                  e.target.value = "";
                }}
              />
            </label>
            <p>
              {data.provider === "openai"
                ? "Uploads are sent to OpenAI for extraction."
                : data.provider === "labels"
                  ? "Local text extraction for labeled PDFs."
                  : "Local Qwen vision · Up to 6 pages. If unavailable, the local text parser will run instead."}
            </p>
            {data.demo && <a href="/api/sample">Download sample invoice</a>}
          </div>
        )}
        {draft && (
          <div className="review">
            <iframe
              title="Invoice PDF"
              src={"/api/invoices/" + draft.id + "/pdf"}
            />
            <fieldset disabled={locked || busy}>
              <div>
                {draft.source} · {draft.status}
                <a href={"/api/invoices/" + draft.id + "/pdf"} target="_blank">
                  PDF <ArrowUpRight />
                </a>
              </div>
              {mail &&
                (mail.state === "preview" ? (
                  <details className="mailPreview">
                    <summary>
                      <Mail />
                      Email preview · Not sent
                    </summary>
                    <span>To {mail.to}</span>
                    <strong>{mail.subject}</strong>
                    <pre>{mail.body}</pre>
                  </details>
                ) : (
                  <section className="mailinfo">
                    <strong>
                      <Mail />
                      {mail.route}
                    </strong>
                    <span role="status">
                      {
                        {
                          pending: "Email queued",
                          retrying: "Delivery delayed · retry scheduled",
                          sent: "Email sent",
                          failed: "Email failed after three attempts",
                        }[mail.state]
                      }
                    </span>
                    {mail.state === "failed" && (
                      <button
                        type="button"
                        onClick={() => retryEmail(draft.id)}
                      >
                        Retry email
                      </button>
                    )}
                  </section>
                ))}
              {draft.email && (
                <section className="mailinfo">
                  <strong>
                    <Mail />
                    {draft.email.sender || "Unknown sender"}
                  </strong>
                  <span>{draft.email.subject || "(No subject)"}</span>
                  <span>
                    {new Date(draft.email.received).toLocaleString()} ·{" "}
                    {draft.email.filename || "PDF"}
                  </span>
                </section>
              )}
              {managerNeeded && (
                <section className="mailinfo">
                  <strong>Manager approval required</strong>
                  {data.managerConfigured ? (
                    <label>
                      Manager password
                      <input
                        type="password"
                        autoComplete="off"
                        value={managerPassword}
                        onChange={(e) => setManagerPassword(e.target.value)}
                      />
                    </label>
                  ) : (
                    <span>
                      Set INVOICEFLOW_MANAGER_PASSWORD and restart to approve.
                    </span>
                  )}
                </section>
              )}
              {!!draft.issues.length && (
                <p role="alert">{draft.issues.join(" ")}</p>
              )}
              <div className="fields">
                {(
                  [
                    "supplier",
                    "number",
                    "issued",
                    "due",
                    "po",
                    "currency",
                    "tax",
                    "total",
                  ] as const
                ).map((k, i) => (
                  <label key={k}>
                    {
                      [
                        "Supplier",
                        "Invoice number",
                        "Issue date",
                        "Due date",
                        "Purchase order",
                        "Currency",
                        "Tax",
                        "Total",
                      ][i]
                    }
                    <input
                      list={k === "po" ? "orders" : undefined}
                      value={draft[k]}
                      onChange={(e) => D({ ...draft, [k]: e.target.value })}
                    />
                  </label>
                ))}
              </div>
              <datalist id="orders">
                {orders.map((o) => (
                  <option key={o.po} value={o.po}>
                    {o.supplier} · {amount(o)}
                  </option>
                ))}
              </datalist>
              {purchase?.items?.length ? (
                <section className="mailinfo">
                  <strong>{purchase.po} · Ordered and received</strong>
                  {purchase.items.map((item, i) => (
                    <span key={i}>
                      {item.description} · {purchase.received[i]} of{" "}
                      {item.quantity} received · {purchase.currency}{" "}
                      {item.unit_price} each
                    </span>
                  ))}
                </section>
              ) : null}
              <h3>Line items</h3>
              {draft.items.map((item, i) => (
                <div className="line" key={i}>
                  {(["description", "quantity", "unit_price"] as const).map(
                    (k, j) => (
                      <label key={k}>
                        {["Description", "Qty", "Unit price"][j]}
                        <input
                          value={item[k]}
                          type={j === 1 ? "number" : "text"}
                          onChange={(e) =>
                            D({
                              ...draft,
                              items: draft.items.map((a, n) =>
                                n === i
                                  ? {
                                      ...a,
                                      [k]:
                                        j === 1
                                          ? +e.target.value
                                          : e.target.value,
                                    }
                                  : a,
                              ),
                            })
                          }
                        />
                      </label>
                    ),
                  )}
                  {!locked && (
                    <button
                      aria-label="Remove item"
                      onClick={() =>
                        D({
                          ...draft,
                          items: draft.items.filter((_, n) => n !== i),
                        })
                      }
                    >
                      <Trash2 />
                    </button>
                  )}
                </div>
              ))}
              {!locked && (
                <button
                  onClick={() =>
                    D({
                      ...draft,
                      items: [
                        ...draft.items,
                        { description: "", quantity: 1, unit_price: "" },
                      ],
                    })
                  }
                >
                  <Plus />
                  Add item
                </button>
              )}
            </fieldset>
          </div>
        )}
        {error && <p role="alert">{error}</p>}
        {draft?.posting && locked && (
          <footer className="qbFooter">
            <span>
              {draft.posting.error ||
                (draft.posting.id
                  ? "QuickBooks sandbox"
                  : "Pending sandbox bill")}
            </span>
            {draft.posting.id ? (
              <a
                href={
                  "https://sandbox.qbo.intuit.com/app/bill?txnId=" +
                  encodeURIComponent(draft.posting.id)
                }
                target="_blank"
                rel="noreferrer"
              >
                Bill #{draft.posting.id} <ArrowUpRight />
              </a>
            ) : qb?.realm === draft.posting.realm ? (
              <button
                disabled={busy}
                onClick={() =>
                  run(
                    () =>
                      api("invoices/" + draft.id + "/quickbooks", {
                        method: "POST",
                      }),
                    "",
                  )
                }
              >
                Retry QuickBooks
              </button>
            ) : (
              <span>Reconnect the original sandbox.</span>
            )}
          </footer>
        )}
        {draft && !locked && (
          <footer>
            <button disabled={busy} onClick={() => save(false)}>
              Save changes
            </button>
            <button
              className="primary"
              disabled={busy}
              onClick={() => save(true)}
            >
              <Check />
              {managerNeeded ? "Approve as manager" : "Approve invoice"}
            </button>
          </footer>
        )}
      </dialog>
    </>
  );
}
export default App;
