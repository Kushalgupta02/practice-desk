"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, ArrowLeft, Download, Eye, FileWarning } from "lucide-react";
import { apiFetch, DocumentExtraction, getApiBase } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { EvidenceViewer, HighlightBox } from "@/components/EvidenceViewer";

type TabKey = "transcription" | "structured" | "warnings" | "json";

export default function ExtractionInspectorPage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const { token } = useAuth();
  const docId = params.id;

  const initialPage = Number(searchParams.get("page") || "1") || 1;
  const initialBboxRaw = searchParams.get("bbox");

  const [data, setData] = useState<DocumentExtraction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>("transcription");
  const [activePage, setActivePage] = useState<number>(initialPage);
  const [highlights, setHighlights] = useState<HighlightBox[]>(() => {
    if (!initialBboxRaw) return [];
    try {
      const parsed = JSON.parse(initialBboxRaw);
      if (Array.isArray(parsed) && parsed.length === 4) {
        return [{ bbox: parsed, label: "Cited evidence", tone: "amber" }];
      }
    } catch {
      // ignore invalid bbox param
    }
    return [];
  });

  const load = useCallback(async () => {
    if (!token || !docId) return;
    setError(null);
    try {
      const res = await apiFetch<DocumentExtraction>(`/documents/${docId}/extraction`, token);
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Access denied or document unavailable");
    }
  }, [token, docId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleExportJson = async () => {
    if (!token || !data) return;
    const res = await fetch(`${getApiBase()}/documents/${docId}/export`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${data.document.original_filename}_extraction.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (error) {
    return (
      <div className="space-y-4">
        <Link href="/documents" className="inline-flex items-center gap-1 text-xs text-sky-700 hover:underline">
          <ArrowLeft className="w-3.5 h-3.5" /> Back to Documents
        </Link>
        <div className="bg-rose-50 border border-rose-200 rounded-lg p-5 text-sm text-rose-800 flex items-center gap-2">
          <AlertTriangle className="w-5 h-5 shrink-0" />
          <span>{error}</span>
        </div>
      </div>
    );
  }

  if (!data || !token) {
    return <p className="text-sm text-slate-500">Loading extraction inspection...</p>;
  }

  const pageObj = data.pages.find((p) => p.page_number === activePage) || data.pages[0] || null;
  const inv = data.structured_invoice;

  const focusEvidence = (page: number, bbox?: number[] | null, label?: string, tone: "amber" | "sky" | "rose" = "amber") => {
    setActivePage(page);
    setHighlights(bbox && bbox.length === 4 ? [{ bbox, label, tone }] : []);
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <Link href="/documents" className="inline-flex items-center gap-1 text-xs text-sky-700 hover:underline mb-1">
            <ArrowLeft className="w-3.5 h-3.5" /> Back to Documents
          </Link>
          <h1 className="text-xl font-bold text-slate-900">{data.document.original_filename}</h1>
          <p className="text-xs text-slate-600">
            Status: <strong>{data.document.status}</strong> ({data.document.stage}) &middot; Type:{" "}
            <strong>{data.document.document_type}</strong> &middot; {data.pages.length} page(s)
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleExportJson()}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slatebrand-900 hover:bg-slate-800 text-white text-xs font-medium"
        >
          <Download className="w-3.5 h-3.5" /> Export JSON
        </button>
      </div>

      {data.document.status === "FAILED" && (
        <div className="bg-rose-50 border border-rose-200 rounded-lg p-4 text-xs text-rose-800">
          <strong>Processing Failed ({data.document.error_stage}):</strong> {data.document.error_message}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left: Extraction Tabs */}
        <div className="lg:col-span-7 bg-white border border-slate-200 rounded-xl shadow-sm overflow-hidden">
          <div className="border-b border-slate-200 bg-slate-50 px-3 pt-2 flex flex-wrap gap-1">
            {(
              [
                ["transcription", "Transcription"],
                ["structured", "Structured Data"],
                ["warnings", `Warnings & Notes (${data.warnings.length})`],
                ["json", "JSON"],
              ] as [TabKey, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={`px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors ${
                  tab === key
                    ? "border-sky-600 text-sky-800 bg-white"
                    : "border-transparent text-slate-600 hover:text-slate-900"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="p-4 space-y-4">
            {tab === "transcription" && (
              <>
                {data.pages.length === 0 ? (
                  <p className="text-xs text-slate-500">No extracted pages available.</p>
                ) : (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs bg-slate-50 border border-slate-200 rounded p-2.5">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="font-medium text-slate-700 mr-1">Pages:</span>
                        {data.pages.map((p) => (
                          <button
                            key={p.page_number}
                            type="button"
                            onClick={() => {
                              setActivePage(p.page_number);
                              setHighlights([]);
                            }}
                            className={`px-2 py-0.5 rounded font-mono ${
                              p.page_number === activePage
                                ? "bg-sky-700 text-white"
                                : "bg-white border border-slate-300 text-slate-700 hover:bg-slate-100"
                            }`}
                          >
                            {p.page_number}
                          </button>
                        ))}
                      </div>
                      {pageObj && (
                        <span className="text-[11px] text-slate-500">
                          {pageObj.extraction_method} &middot; rot {pageObj.applied_rotation_deg}&deg; &middot; skew{" "}
                          {pageObj.deskew_angle_deg}&deg; &middot; conf{" "}
                          {pageObj.avg_confidence != null ? (pageObj.avg_confidence * 100).toFixed(1) + "%" : "N/A"}
                        </span>
                      )}
                    </div>

                    {pageObj && (
                      <div className="space-y-4">
                        <div>
                          <h3 className="text-xs font-semibold text-slate-700 mb-1.5">
                            Reading-Order Transcription (Page {pageObj.page_number})
                          </h3>
                          <pre className="whitespace-pre-wrap text-xs font-mono bg-slate-50 border border-slate-200 rounded p-3 max-h-[340px] overflow-auto text-slate-800">
                            {pageObj.transcription_text || "(No text extracted on this page)"}
                          </pre>
                        </div>

                        {pageObj.tables.length > 0 && (
                          <div className="space-y-3">
                            <h3 className="text-xs font-semibold text-slate-700">
                              Preserved Tables ({pageObj.tables.length})
                            </h3>
                            {pageObj.tables.map((tbl) => (
                              <div key={tbl.table_index} className="overflow-x-auto border border-slate-200 rounded">
                                <table className="w-full text-left text-[11px] border-collapse">
                                  <thead>
                                    <tr className="bg-slate-100 border-b border-slate-200">
                                      {tbl.headers.map((h, hi) => (
                                        <th key={hi} className="py-1.5 px-2 font-semibold text-slate-700">
                                          {h}
                                        </th>
                                      ))}
                                    </tr>
                                  </thead>
                                  <tbody className="divide-y divide-slate-100">
                                    {tbl.rows.map((r, ri) => (
                                      <tr key={ri}>
                                        {r.map((cell, ci) => (
                                          <td key={ci} className="py-1 px-2 text-slate-800">
                                            {cell || <span className="text-slate-300">&mdash;</span>}
                                          </td>
                                        ))}
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </>
                )}
              </>
            )}

            {tab === "structured" && (
              <div className="space-y-4">
                {inv ? (
                  <>
                    {inv.has_total_mismatch && (
                      <div className="bg-amber-50 border border-amber-300 rounded-lg p-3 text-xs text-amber-900 flex items-start gap-2">
                        <FileWarning className="w-4 h-4 shrink-0 mt-0.5 text-amber-700" />
                        <div>
                          <strong>Reconciliation Discrepancy Flagged:</strong> {inv.mismatch_details}
                        </div>
                      </div>
                    )}

                    <div className="grid grid-cols-2 gap-3 text-xs">
                      {[
                        ["Document Kind", inv.doc_kind, "invoice_number"],
                        ["Invoice / Credit Note No.", inv.invoice_number, "invoice_number"],
                        ["Original Invoice Ref", inv.original_invoice_ref, "original_invoice_ref"],
                        ["Date / Currency", [inv.invoice_date, inv.currency].filter(Boolean).join(" | "), "invoice_date"],
                        ["Supplier / Seller", inv.vendor_name, "vendor_name"],
                        ["Supplier GSTIN", inv.vendor_gstin, "vendor_gstin"],
                        ["Buyer / Bill-To", inv.buyer_name, "buyer_name"],
                        ["Manufacturer (distinct)", inv.manufacturer_name, "manufacturer_name"],
                        ["Computed Line Sum", inv.computed_line_sum?.toLocaleString() ?? null, "subtotal_amount"],
                        ["Subtotal", inv.subtotal_amount?.toLocaleString() ?? null, "subtotal_amount"],
                        ["Tax Amount", inv.tax_amount?.toLocaleString() ?? null, "tax_amount"],
                        ["Printed Total", inv.total_amount?.toLocaleString() ?? null, "total_amount"],
                      ].map(([label, val, provKey]) => {
                        const prov = inv.provenance?.[provKey as string] as
                          | { page_number?: number; bbox?: number[] }
                          | undefined;
                        return (
                          <div key={String(label)} className="border border-slate-200 rounded p-2.5 bg-slate-50/50">
                            <div className="flex items-center justify-between">
                              <span className="text-[11px] text-slate-500">{label}</span>
                              {prov?.page_number && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    focusEvidence(prov.page_number!, prov.bbox || null, String(label), "sky")
                                  }
                                  className="text-[10px] text-sky-700 hover:underline inline-flex items-center gap-0.5"
                                >
                                  <Eye className="w-3 h-3" /> p.{prov.page_number}
                                </button>
                              )}
                            </div>
                            <div className="font-semibold text-slate-900 mt-0.5">
                              {val || <span className="text-slate-400 font-normal">Missing (not 0)</span>}
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    <div>
                      <h3 className="text-xs font-semibold text-slate-700 mb-2">
                        Line Items ({inv.line_items.length})
                      </h3>
                      <div className="overflow-x-auto border border-slate-200 rounded">
                        <table className="w-full text-left text-[11px] border-collapse">
                          <thead>
                            <tr className="bg-slate-100 border-b border-slate-200 text-slate-700">
                              <th className="py-1.5 px-2">#</th>
                              <th className="py-1.5 px-2">SKU</th>
                              <th className="py-1.5 px-2">Description</th>
                              <th className="py-1.5 px-2">Qty</th>
                              <th className="py-1.5 px-2">Unit Price</th>
                              <th className="py-1.5 px-2">Amount</th>
                              <th className="py-1.5 px-2">Page</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {inv.line_items.map((li) => (
                              <tr key={li.line_index} className="hover:bg-slate-50">
                                <td className="py-1 px-2 text-slate-500">{li.line_index}</td>
                                <td className="py-1 px-2 font-mono">{li.sku || "—"}</td>
                                <td className="py-1 px-2">{li.description}</td>
                                <td className="py-1 px-2">
                                  {li.quantity != null ? `${li.quantity} ${li.uom || ""}`.trim() : "—"}
                                </td>
                                <td className="py-1 px-2">{li.unit_price != null ? li.unit_price.toLocaleString() : "—"}</td>
                                <td className="py-1 px-2 font-medium">
                                  {li.amount != null ? li.amount.toLocaleString() : "—"}
                                </td>
                                <td className="py-1 px-2">
                                  <button
                                    type="button"
                                    onClick={() => focusEvidence(li.page_number, li.bbox, `Line ${li.line_index}`)}
                                    className="text-sky-700 hover:underline"
                                  >
                                    p.{li.page_number}
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </>
                ) : (
                  <div className="space-y-2">
                    <p className="text-xs text-slate-600">
                      Non-invoice document ({data.document.document_type}). Extracted entity/field records:
                    </p>
                    {data.extracted_fields.map((ef) => (
                      <div key={ef.id} className="border border-slate-200 rounded p-2.5 text-xs flex justify-between gap-2">
                        <div>
                          <span className="font-mono text-[11px] text-slate-500">{ef.field_name}:</span>{" "}
                          <strong className="text-slate-900">{ef.field_value || "(Flagged / Null)"}</strong>
                        </div>
                        <button
                          type="button"
                          onClick={() => focusEvidence(ef.page_number, ef.bbox, ef.field_name)}
                          className="text-sky-700 hover:underline shrink-0"
                        >
                          p.{ef.page_number}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {tab === "warnings" && (
              <div className="space-y-3">
                {data.warnings.length === 0 ? (
                  <p className="text-xs text-slate-500">
                    No reconciliation mismatches, handwritten notes, or ambiguous regions flagged.
                  </p>
                ) : (
                  data.warnings.map((w) => (
                    <div
                      key={w.id}
                      className={`rounded-lg border p-3 text-xs space-y-1 ${
                        w.severity === "needs_review" || w.category === "ambiguous_region"
                          ? "bg-rose-50 border-rose-200 text-rose-900"
                          : w.severity === "warning"
                            ? "bg-amber-50 border-amber-200 text-amber-900"
                            : "bg-sky-50 border-sky-200 text-sky-900"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold">
                          [{w.category}] {w.field_name}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            focusEvidence(
                              w.page_number,
                              w.bbox,
                              w.field_name,
                              w.category === "ambiguous_region" ? "rose" : "amber"
                            )
                          }
                          className="px-2 py-0.5 rounded bg-white border border-current text-[11px] font-medium"
                        >
                          Highlight p.{w.page_number}
                        </button>
                      </div>
                      {w.field_value && (
                        <p>
                          Value: <strong>{w.field_value}</strong>
                        </p>
                      )}
                      <p className="text-[11px] opacity-90">{w.source_text}</p>
                      {w.confidence != null && (
                        <p className="text-[10px] font-mono">
                          Confidence: {(w.confidence * 100).toFixed(1)}% &middot; Method: {w.extraction_method}
                        </p>
                      )}
                    </div>
                  ))
                )}
              </div>
            )}

            {tab === "json" && (
              <pre className="text-[11px] font-mono bg-slate-900 text-slate-100 rounded-lg p-3 max-h-[540px] overflow-auto">
                {JSON.stringify(data, null, 2)}
              </pre>
            )}
          </div>
        </div>

        {/* Right: Interactive Evidence Viewer */}
        <div className="lg:col-span-5 lg:sticky lg:top-24">
          <EvidenceViewer
            documentId={docId}
            documentName={data.document.original_filename}
            pageNumber={activePage}
            totalPages={Math.max(1, data.pages.length)}
            highlights={highlights}
            token={token}
            onPageChange={(pg) => {
              setActivePage(pg);
              setHighlights([]);
            }}
          />
        </div>
      </div>
    </div>
  );
}
