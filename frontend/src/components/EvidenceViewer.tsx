"use client";

import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, ExternalLink, AlertTriangle } from "lucide-react";
import { fetchAuthorizedBlobUrl } from "@/lib/api";

export interface HighlightBox {
  bbox: number[]; // normalized [x0, y0, x1, y1]
  label?: string;
  tone?: "amber" | "sky" | "rose";
}

interface EvidenceViewerProps {
  documentId: string;
  documentName?: string;
  pageNumber: number;
  totalPages?: number;
  highlights?: HighlightBox[];
  token: string;
  onPageChange?: (page: number) => void;
}

export function EvidenceViewer({
  documentId,
  documentName,
  pageNumber,
  totalPages = 1,
  highlights = [],
  token,
  onPageChange,
}: EvidenceViewerProps) {
  const [imgUrl, setImgUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  useEffect(() => {
    let active = true;
    let createdUrl: string | null = null;
    setLoading(true);
    setError(null);

    fetchAuthorizedBlobUrl(`/documents/${documentId}/pages/${pageNumber}/image`, token)
      .then((url) => {
        if (!active) {
          URL.revokeObjectURL(url);
          return;
        }
        createdUrl = url;
        setImgUrl(url);
      })
      .catch((err: Error) => {
        if (active) {
          setImgUrl(null);
          setError(err.message || "Unable to load rendered page image.");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [documentId, pageNumber, token]);

  const handleOpenRaw = async () => {
    try {
      const url = await fetchAuthorizedBlobUrl(`/documents/${documentId}/content`, token);
      window.open(url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open source document");
    }
  };

  const toneClasses: Record<string, string> = {
    amber: "border-amber-500 bg-amber-400/20",
    sky: "border-sky-500 bg-sky-400/20",
    rose: "border-rose-600 bg-rose-500/20",
  };

  return (
    <div className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden flex flex-col">
      <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="min-w-0">
          <p className="font-semibold text-slate-900 truncate">{documentName || "Evidence Page"}</p>
          <p className="text-slate-500">
            Page {pageNumber} of {totalPages}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {onPageChange && totalPages > 1 && (
            <div className="flex items-center border border-slate-300 rounded bg-white">
              <button
                type="button"
                disabled={pageNumber <= 1}
                onClick={() => onPageChange(pageNumber - 1)}
                className="p-1 disabled:opacity-40 hover:bg-slate-100"
                aria-label="Previous page"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <span className="px-2 font-mono text-[11px]">
                {pageNumber}/{totalPages}
              </span>
              <button
                type="button"
                disabled={pageNumber >= totalPages}
                onClick={() => onPageChange(pageNumber + 1)}
                className="p-1 disabled:opacity-40 hover:bg-slate-100"
                aria-label="Next page"
              >
                <ChevronRight className="w-4 h-4" />
              </button>
            </div>
          )}
          <button
            type="button"
            onClick={handleOpenRaw}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 font-medium"
          >
            <ExternalLink className="w-3.5 h-3.5" />
            Original File
          </button>
        </div>
      </div>

      <div className="p-3 bg-slate-100 min-h-[380px] flex items-center justify-center overflow-auto">
        {loading && <span className="text-xs text-slate-500">Rendering page evidence...</span>}
        {!loading && error && (
          <div className="flex items-center gap-2 text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded px-3 py-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        {!loading && !error && imgUrl && (
          <div className="relative inline-block shadow border border-slate-300 bg-white max-w-full">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={imgUrl} alt={`Page ${pageNumber}`} className="block max-w-full h-auto" />
            {highlights.map((h, i) => {
              if (!h.bbox || h.bbox.length !== 4) return null;
              const [x0, y0, x1, y1] = h.bbox;
              const style = {
                left: `${Math.max(0, x0 * 100)}%`,
                top: `${Math.max(0, y0 * 100)}%`,
                width: `${Math.max(1, (x1 - x0) * 100)}%`,
                height: `${Math.max(1, (y1 - y0) * 100)}%`,
              };
              const cls = toneClasses[h.tone || "amber"] || toneClasses.amber;
              return (
                <div
                  key={i}
                  style={style}
                  title={h.label || "Source evidence"}
                  className={`absolute border-2 rounded-sm pointer-events-none ${cls}`}
                >
                  {h.label && (
                    <span className="absolute -top-5 left-0 bg-slate-900 text-white text-[10px] px-1.5 py-0.5 rounded whitespace-nowrap">
                      {h.label}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
