import type { ProgressJob } from '../types/api';

export interface ApiResult {
  ok?: boolean;
  message?: string;
  ledgerCorrupt?: boolean;
  cancelled?: boolean;
  _http?: number;
  _down?: boolean;
}

export async function apiRequest<T extends object = ApiResult>(
  url: string,
  body?: Record<string, unknown>,
): Promise<T & ApiResult> {
  const init: RequestInit =
    body === undefined
      ? { cache: 'no-store' }
      : {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json;charset=UTF-8',
            'X-Console-Request': '1',
            'X-Requested-With': 'dispatch-console',
          },
          body: JSON.stringify(body),
        };
  try {
    const res = await fetch(url, init);
    const data = await res
      .json()
      .catch(() => ({ ok: false, message: `返回内容读不出来（HTTP ${res.status}）` }));
    return Object.assign(data || {}, { _http: res.status }) as T & ApiResult;
  } catch {
    return { ok: false, _down: true, message: '连不上操作台服务，请确认它还开着' } as T & ApiResult;
  }
}

export function makeJobId(scope: string): string {
  return `${scope}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
}

export function subscribeProgressSSE(
  jobId: string,
  onJobs: (jobs: ProgressJob[], done: boolean) => void,
  onFallback: () => void,
): EventSource | null {
  if (typeof EventSource === 'undefined') return null;
  const es = new EventSource(`/api/v2/progress/stream?jobId=${encodeURIComponent(jobId)}`);
  es.addEventListener('progress', (ev: MessageEvent) => {
    try {
      const payload = JSON.parse(ev.data || '{}') as { jobs?: ProgressJob[]; done?: boolean };
      onJobs(payload.jobs || [], !!payload.done);
      if (payload.done) es.close();
    } catch {
      // ignore malformed frame
    }
  });
  es.addEventListener('done', () => {
    es.close();
  });
  es.onerror = () => {
    try {
      es.close();
    } catch {
      // ignore
    }
    onFallback();
  };
  return es;
}
