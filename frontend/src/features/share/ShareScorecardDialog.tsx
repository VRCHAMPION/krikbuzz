import { useEffect, useRef, useState } from 'react';
import { Check, Copy, Download, Link2, RefreshCw, Share2, X } from 'lucide-react';
import type { LiveView } from '@/lib/live/liveState';
import {
  buildShareText,
  captureShareSnapshot,
  renderShareCardCanvas,
  type ShareFormat,
  type ShareSnapshot,
} from './shareCard';

export function ShareScorecardDialog({
  open,
  onClose,
  liveView,
}: {
  open: boolean;
  onClose: () => void;
  liveView: LiveView | null;
}) {
  if (!open || !liveView) return null;
  return <ShareScorecardDialogInner key="open" onClose={onClose} liveView={liveView} />;
}

function ShareScorecardDialogInner({
  onClose,
  liveView,
}: {
  onClose: () => void;
  liveView: LiveView;
}) {
  const [format, setFormat] = useState<ShareFormat>('landscape');
  const [frozenSnap, setFrozenSnap] = useState<ShareSnapshot>(() => captureShareSnapshot(liveView));
  const [feedback, setFeedback] = useState<string | null>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);

  const liveSeq = liveView.lastApplied;
  useEffect(() => {
    closeBtnRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  useEffect(() => {
    if (!canvasRef.current) return;
    const canvas = canvasRef.current;
    renderShareCardCanvas(canvas, frozenSnap, format);
    if (typeof document !== 'undefined' && document.fonts?.ready) {
      let active = true;
      void document.fonts.ready.then(() => {
        if (active && canvasRef.current === canvas) {
          renderShareCardCanvas(canvas, frozenSnap, format);
        }
      });
      return () => {
        active = false;
      };
    }
    return undefined;
  }, [frozenSnap, format]);

  const isBehindLive = liveSeq > frozenSnap.lastApplied;
  const shareText = buildShareText(frozenSnap);
  const shareUrl =
    typeof window !== 'undefined'
      ? `${window.location.origin}/?cycle=${frozenSnap.cycle}&seq=${frozenSnap.lastApplied}`
      : '/';

  const notify = (msg: string) => {
    setFeedback(msg);
    setTimeout(() => setFeedback((cur) => (cur === msg ? null : cur)), 3000);
  };

  const refreshSnapshot = () => {
    if (liveView) {
      setFrozenSnap(captureShareSnapshot(liveView));
      notify('Updated to latest score.');
    }
  };

  const copyText = async () => {
    try {
      await navigator.clipboard.writeText(`${shareText}\n${shareUrl}`);
      notify('Score text copied.');
    } catch {
      notify('Copy is unavailable in this browser.');
    }
  };

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(shareUrl);
      notify('Link copied.');
    } catch {
      notify('Copy is unavailable in this browser.');
    }
  };

  const downloadPng = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    try {
      const dataUrl = canvas.toDataURL('image/png');
      const link = document.createElement('a');
      link.download = `krikbuzz-match-${frozenSnap.cycle}-${frozenSnap.runs}-${frozenSnap.wickets}-${format}.png`;
      link.href = dataUrl;
      link.click();
      notify('Share card image downloaded.');
    } catch {
      notify('Could not export image.');
    }
  };

  const canNativeShare = typeof navigator !== 'undefined' && typeof navigator.share === 'function';

  const nativeShare = async () => {
    if (!canNativeShare) return;
    try {
      const canvas = canvasRef.current;
      let files: File[] | undefined;
      if (
        canvas &&
        typeof canvas.toBlob === 'function' &&
        typeof navigator.canShare === 'function'
      ) {
        const blob = await new Promise<Blob | null>((resolve) =>
          canvas.toBlob((b) => resolve(b), 'image/png'),
        );
        if (blob) {
          const file = new File([blob], `krikbuzz-match-${frozenSnap.cycle}-${format}.png`, {
            type: 'image/png',
          });
          if (navigator.canShare({ files: [file] })) files = [file];
        }
      }
      await navigator.share(
        files
          ? { title: 'Krikbuzz Live', text: shareText, files }
          : { title: 'Krikbuzz Live', text: shareText, url: shareUrl },
      );
      notify('Shared.');
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return;
      notify('Sharing cancelled or unavailable.');
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center p-0 sm:items-center sm:p-4">
      <button
        type="button"
        aria-label="Close share scorecard dialog"
        onClick={onClose}
        className="fixed inset-0 bg-black/55"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="share-card-title"
        className="relative z-10 max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-t-2xl border border-line-strong bg-surface p-4 shadow-xl sm:rounded-2xl sm:p-5"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="share-card-title" className="text-base font-bold text-ink">
              Share Scorecard
            </h2>
            <p className="text-xs text-muted">
              Captured at ball #{frozenSnap.lastApplied} ({frozenSnap.capturedAtLabel}) · Public
              match data only
            </p>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close share dialog"
            className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-line text-ink-2 hover:text-ink"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex rounded-lg border border-line bg-surface-2 p-0.5 text-xs font-bold">
            <button
              type="button"
              aria-pressed={format === 'landscape'}
              onClick={() => setFormat('landscape')}
              className={`rounded-md px-3 py-1 ${
                format === 'landscape' ? 'bg-accent text-accent-ink' : 'text-ink-2 hover:text-ink'
              }`}
            >
              Landscape (1200×630)
            </button>
            <button
              type="button"
              aria-pressed={format === 'square'}
              onClick={() => setFormat('square')}
              className={`rounded-md px-3 py-1 ${
                format === 'square' ? 'bg-accent text-accent-ink' : 'text-ink-2 hover:text-ink'
              }`}
            >
              Square (1080×1080)
            </button>
          </div>
          {isBehindLive && (
            <button
              type="button"
              onClick={refreshSnapshot}
              className="inline-flex items-center gap-1.5 rounded-lg border border-accent/50 bg-accent-soft px-2.5 py-1 text-xs font-bold text-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Update to live score
            </button>
          )}
        </div>

        <div className="mt-3 overflow-hidden rounded-xl border border-line bg-[#071128]">
          <canvas
            ref={canvasRef}
            aria-label={`Generated ${format} scorecard image for ${frozenSnap.battingTeamName} ${frozenSnap.runs}/${frozenSnap.wickets}`}
            className={`mx-auto block h-auto w-full ${format === 'square' ? 'max-w-md' : ''}`}
          />
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          {canNativeShare && (
            <button
              type="button"
              onClick={() => void nativeShare()}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-accent px-3.5 text-xs font-bold text-accent-ink hover:brightness-105"
            >
              <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
              Share
            </button>
          )}
          <button
            type="button"
            onClick={downloadPng}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-line-strong bg-surface-2 px-3.5 text-xs font-bold text-ink hover:border-accent hover:text-accent"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Download PNG
          </button>
          <button
            type="button"
            onClick={() => void copyText()}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-line-strong bg-surface-2 px-3.5 text-xs font-bold text-ink hover:border-accent hover:text-accent"
          >
            <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            Copy text
          </button>
          <button
            type="button"
            onClick={() => void copyLink()}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-line-strong bg-surface-2 px-3.5 text-xs font-bold text-ink hover:border-accent hover:text-accent"
          >
            <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
            Copy link
          </button>
        </div>

        {feedback && (
          <p
            role="status"
            aria-live="polite"
            className="mt-2.5 inline-flex items-center gap-1.5 text-xs font-semibold text-ok"
          >
            <Check className="h-3.5 w-3.5" aria-hidden="true" />
            {feedback}
          </p>
        )}
      </div>
    </div>
  );
}
