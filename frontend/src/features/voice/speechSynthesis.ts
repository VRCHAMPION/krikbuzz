import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Transforms unambiguous cricket notation into natural spoken English/Hindi-safe phrasing
 * and strips URLs, JSON punctuation, UUIDs, and internal identifiers.
 */
export function formatCricketForSpeech(raw: string): string {
  let text = raw
    // Drop URLs and UUID-like tokens.
    .replace(/https?:\/\/\S+/gi, '')
    .replace(/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi, '')
    .replace(/[{}[\]]/g, ' ')
    // "24 from 12" -> "24 runs required from 12 balls" (when unambiguous with "need/from")
    .replace(/\b(\d+)\s+(?:runs?\s+)?from\s+(\d+)\s*(?:balls?)?\b/gi, (_, r: string, b: string) => {
      const ru = Number(r) === 1 ? 'run' : 'runs';
      const bu = Number(b) === 1 ? 'ball' : 'balls';
      return `${r} ${ru} from ${b} ${bu}`;
    })
    // "RRR 9.50" -> "Required run rate, 9 point 5 runs per over"
    .replace(/\bRRR\s+(\d+)\.(\d+)\b/gi, (_, a: string, b: string) => {
      const trimmed = b.replace(/0+$/, '');
      const dec = trimmed ? `${a} point ${trimmed}` : a;
      return `Required run rate, ${dec} runs per over`;
    })
    // "CRR 8.00" -> "Current run rate, 8 runs per over"
    .replace(/\bCRR\s+(\d+)\.(\d+)\b/gi, (_, a: string, b: string) => {
      const trimmed = b.replace(/0+$/, '');
      const dec = trimmed ? `${a} point ${trimmed}` : a;
      return `Current run rate, ${dec} runs per over`;
    })
    // "17.3 overs" or "17.3 ov" -> "17 overs and 3 balls"
    .replace(/\b(\d+)\.([0-5])\s*(?:overs?|ov)\b/gi, (_, ov: string, bl: string) => {
      const ovU = Number(ov) === 1 ? 'over' : 'overs';
      const bNum = Number(bl);
      if (bNum === 0) return `${ov} ${ovU}`;
      const bU = bNum === 1 ? 'ball' : 'balls';
      return `${ov} ${ovU} and ${bNum} ${bU}`;
    })
    // "152/4" -> "152 runs for 4 wickets" (avoid matching dates like 2026/12 or ratios with >10 wickets)
    .replace(/\b(\d{1,3})\/(10|[0-9])\b/g, (_, r: string, w: string) => {
      const ru = Number(r) === 1 ? 'run' : 'runs';
      const wu = Number(w) === 1 ? 'wicket' : 'wickets';
      return `${r} ${ru} for ${w} ${wu}`;
    })
    .replace(/\s{2,}/g, ' ')
    .trim();
  if (text.length > 600) text = text.slice(0, 600);
  return text;
}

function synthAvailable(): boolean {
  try {
    return typeof window !== 'undefined' && 'speechSynthesis' in window && !!window.speechSynthesis;
  } catch {
    return false;
  }
}

export function useSpeechSynthesis(scopeKey = 'demo') {
  const supported = synthAvailable();
  const [speakingId, setSpeakingId] = useState<string | null>(null);
  const speakingIdRef = useRef<string | null>(null);

  const stop = useCallback(() => {
    speakingIdRef.current = null;
    setSpeakingId(null);
    if (!synthAvailable()) return;
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    return () => {
      stop();
    };
  }, [scopeKey, stop]);

  const speak = useCallback(
    (id: string, rawText: string, lang: 'en-IN' | 'hi-IN' = 'en-IN') => {
      if (!synthAvailable()) return;
      if (speakingIdRef.current === id) {
        stop();
        return;
      }
      stop();
      const spoken = formatCricketForSpeech(rawText);
      if (!spoken) return;

      const utter = new SpeechSynthesisUtterance(spoken);
      utter.lang = lang;
      // Prefer an installed local voice matching the requested language where available.
      try {
        const voices = window.speechSynthesis.getVoices();
        const match =
          voices.find((v) => v.lang.toLowerCase() === lang.toLowerCase() && v.localService) ??
          voices.find((v) => v.lang.toLowerCase().startsWith(lang.slice(0, 2).toLowerCase()));
        if (match) utter.voice = match;
      } catch {
        /* use default browser voice */
      }
      speakingIdRef.current = id;
      setSpeakingId(id);
      utter.onend = () => {
        if (speakingIdRef.current === id) {
          speakingIdRef.current = null;
          setSpeakingId(null);
        }
      };
      utter.onerror = () => {
        if (speakingIdRef.current === id) {
          speakingIdRef.current = null;
          setSpeakingId(null);
        }
      };
      try {
        window.speechSynthesis.speak(utter);
      } catch {
        stop();
      }
    },
    [stop],
  );

  return { supported, speakingId, speak, stop };
}
