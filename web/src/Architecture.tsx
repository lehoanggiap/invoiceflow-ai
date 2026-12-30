import { useState } from "react";
import {
  ArrowRight,
  FileUp,
  ScanText,
  ListChecks,
  UserCheck,
  Database,
  Layers,
  TriangleAlert,
  CopyX,
  CircleCheck,
} from "lucide-react";
import "./architecture.css";

const stages = [
  [
    FileUp,
    "Upload PDF",
    "React + FastAPI",
    "The API checks for a duplicate file before sending anything to the model.",
  ],
  [
    ScanText,
    "Extract fields",
    "Qwen + Ollama",
    "AI reads the supplier, dates, order number, line items and totals on the local machine.",
  ],
  [
    ListChecks,
    "Check invoice",
    "Python + Pydantic",
    "The API checks the math and matches the supplier, currency and total to the purchase order.",
  ],
  [
    UserCheck,
    "Review and approve",
    "React + FastAPI",
    "A reviewer compares the fields with the PDF. Only invoices that pass all checks can be approved.",
  ],
] as const;
const examples = [
  [
    "Price mismatch",
    TriangleAlert,
    2,
    "Approval blocked",
    "The invoice is $100 over the order. A reviewer must resolve the difference before approval.",
    ["Invoice", "$2,520"],
    ["Purchase order", "$2,420"],
  ],
  [
    "Matching order",
    CircleCheck,
    3,
    "Ready for approval",
    "All checks pass. A reviewer can approve the invoice and lock the record.",
    ["Invoice", "$1,816.50"],
    ["Purchase order", "$1,816.50"],
  ],
  [
    "Duplicate PDF",
    CopyX,
    0,
    "Duplicate blocked",
    "The file matches a PDF already on record. Processing stops before another AI call.",
    ["Existing PDF", "INV-4086"],
    ["New upload", "Same file"],
  ],
] as const;
export default function Architecture() {
  const [selected, choose] = useState(0);
  const [, Icon, active, result, detail, ...metrics] = examples[selected];
  return (
    <div className="architecture">
      <div className="brand">
        <b>
          <Layers />
        </b>
        InvoiceFlow <small>AI</small>
        <span>System architecture</span>
      </div>
      <h1>From PDF to invoice approval</h1>
      <p>
        AI reads the invoice. Business rules flag discrepancies. A person
        decides whether to approve it.
      </p>
      <div className="map">
        <div className="path">
          {stages.map(([Symbol, label, tech, text], index) => (
            <div
              key={label}
              className={"stage " + (index === active ? "current" : "")}
            >
              <div>
                <Symbol />
                <span>0{index + 1}</span>
              </div>
              <h2>{label}</h2>
              <p>{text}</p>
              <strong>{tech}</strong>
              {index < 3 && <ArrowRight className="link" />}
            </div>
          ))}
        </div>
        <div className="storage">
          <Database /> <strong>PostgreSQL</strong>{" "}
          <span>
            Original PDFs, invoice records, purchase orders and approval history
          </span>
        </div>
      </div>
      <div className="case">
        <div className="switch">
          <strong>Example invoices</strong>
          {examples.map(([title], i) => (
            <button
              key={title}
              aria-pressed={selected === i}
              onClick={() => choose(i)}
            >
              {title}
            </button>
          ))}
        </div>
        <div className="outcome" aria-live="polite">
          {metrics.map(([label, value]) => (
            <div key={label}>
              {label}
              <strong>{value}</strong>
            </div>
          ))}
          <div className={"decision " + (selected === 1 ? "ok" : "")}>
            <strong>
              <Icon />
              {result}
            </strong>
            {detail}
          </div>
        </div>
      </div>
      <div className="note">
        Local processing is the default. OpenAI is optional and requires
        explicit configuration.
      </div>
    </div>
  );
}
