import { apiRequest } from './client';

export interface AskAsOf {
  matchId: string;
  cycle: number;
  seq: number;
  innings: number;
  overs: string;
  label: string | null;
}

export interface AskFact {
  id: string;
  label: string;
  value: string;
  scope: string;
  seqRange: string;
  estimate?: boolean;
}

export interface AskEvidenceRow {
  label: string;
  value: string;
  detail?: string;
}

export interface AskResponse {
  answer: string;
  kind: 'answer' | 'clarification' | 'refusal';
  status: 'answered' | 'insufficient_data' | 'ambiguous' | 'refusal';
  intent: string;
  mode: string;
  usedFallback: boolean;
  asOf: AskAsOf;
  asOfSeq: number;
  facts: AskFact[];
  evidence: AskEvidenceRow[];
  assumptions: string[];
  premiseCheck?: {
    player: string;
    claimed: number;
    actual: number;
    verdict: 'correct' | 'incorrect';
  };
}

export function askMatch(
  matchId: string,
  question: string,
  token?: string | null,
  signal?: AbortSignal,
): Promise<AskResponse> {
  return apiRequest<AskResponse>(`/api/matches/${matchId}/ask`, {
    method: 'POST',
    body: { question },
    token: token ?? undefined,
    signal,
  });
}
