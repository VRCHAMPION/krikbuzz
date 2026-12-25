import { useCallback, useEffect, useRef, useState } from 'react';

export type VoiceLang = 'en-IN' | 'hi-IN';

interface SpeechRecognitionResultLike {
  readonly 0: { readonly transcript: string };
  readonly isFinal: boolean;
}

interface SpeechRecognitionEventLike extends Event {
  readonly results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionErrorEventLike extends Event {
  readonly error: string;
}

interface SpeechRecognitionLike extends EventTarget {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  const win = window as Window & {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null;
}

export const VOICE_MAX_DURATION_MS = 15_000;

export interface VoiceInputState {
  supported: boolean;
  listening: boolean;
  lang: VoiceLang;
  setLang: (lang: VoiceLang) => void;
  error: string | null;
  permissionDenied: boolean;
  start: () => void;
  stop: () => void;
}

/**
 * Browser-native Web Speech API wrapper (BONUS-004).
 * - Never auto-starts, never records/stores audio, never sends audio to Krikbuzz backend.
 * - Defaults to `en-IN`, stops automatically after 15 s, cleans up on unmount / tab hide / match change.
 * - Never auto-submits transcripts; caller inserts transcript into the input for review & edit.
 */
export function useVoiceInput({
  matchId,
  onTranscript,
}: {
  matchId: string;
  onTranscript: (text: string) => void;
}): VoiceInputState {
  const supported = getRecognitionCtor() !== null;
  const [listening, setListening] = useState(false);
  const [lang, setLang] = useState<VoiceLang>('en-IN');
  const [error, setError] = useState<string | null>(null);
  const [permissionDenied, setPermissionDenied] = useState(false);

  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onTranscriptRef = useRef(onTranscript);
  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

  const stop = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    const rec = recRef.current;
    recRef.current = null;
    if (rec) {
      rec.onresult = null;
      rec.onerror = null;
      rec.onend = null;
      try {
        rec.abort();
      } catch {
        /* ignore double-abort */
      }
    }
    setListening(false);
  }, []);

  // Cancel cleanly when match changes, tab hides, or component unmounts.
  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === 'hidden') stop();
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      document.removeEventListener('visibilitychange', onVis);
      stop();
    };
  }, [matchId, stop]);

  const start = useCallback(() => {
    if (listening) {
      stop();
      return;
    }
    const Ctor = getRecognitionCtor();
    if (!Ctor) {
      setError('Voice input is not supported in this browser.');
      return;
    }
    if (permissionDenied) {
      setError(
        'Microphone permission is blocked. Allow microphone access in your browser site settings to use voice input.',
      );
      return;
    }
    setError(null);
    let rec: SpeechRecognitionLike;
    try {
      rec = new Ctor();
    } catch {
      setError('Could not start voice recognition in this browser.');
      return;
    }
    rec.lang = lang;
    rec.continuous = false;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    recRef.current = rec;

    rec.onresult = (event) => {
      const parts: string[] = [];
      for (let i = 0; i < event.results.length; i += 1) {
        const chunk = event.results[i]?.[0]?.transcript;
        if (chunk) parts.push(chunk);
      }
      const joined = parts.join(' ').trim();
      if (joined) onTranscriptRef.current(joined);
    };

    rec.onerror = (event) => {
      const code = event.error;
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        setPermissionDenied(true);
        setError(
          'Microphone permission is blocked. Allow microphone access in your browser site settings to use voice input.',
        );
      } else if (code === 'no-speech') {
        setError('No speech detected. Try speaking again or type your question.');
      } else if (code === 'audio-capture') {
        setError('No microphone was found on this device.');
      } else if (code === 'network') {
        setError('Speech recognition network error. Check your connection or type your question.');
      } else if (code !== 'aborted') {
        setError('Could not recognise speech. Please try again or type your question.');
      }
      stop();
    };

    rec.onend = () => {
      if (recRef.current === rec) stop();
    };

    try {
      setListening(true);
      rec.start();
      timerRef.current = setTimeout(() => {
        stop();
      }, VOICE_MAX_DURATION_MS);
    } catch {
      setError('Microphone could not start. Please try again.');
      stop();
    }
  }, [lang, listening, permissionDenied, stop]);

  return { supported, listening, lang, setLang, error, permissionDenied, start, stop };
}
