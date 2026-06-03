import axios, {
  type AxiosError,
  type AxiosInstance,
  type AxiosRequestConfig,
} from 'axios';
import {
  AppError,
  authError,
  conflictError,
  networkError,
  rateLimitError,
  serverError,
} from '../../domain/errors.js';
import { withRetry } from '../../runtime/retry.js';

export interface HttpApiClientOptions {
  baseUrl: string;
  /** If provided, attaches Bearer token to every request */
  getToken?: () => Promise<string>;
  /** Skip auth entirely (for local/mock testing) */
  skipAuth?: boolean;
}

/**
 * Convert any error (typically AxiosError) into a structured AppError.
 */
export function extractError(err: unknown): AppError {
  if (err instanceof AppError) return err;

  if (err instanceof Error && 'isAxiosError' in err) {
    const axErr = err as AxiosError;
    const data = axErr.response?.data as any;
    const status = axErr.response?.status;
    const correlationId = (axErr.response?.headers as Record<string, string>)?.['x-correlation-id']
      || (axErr.response?.headers as Record<string, string>)?.['x-request-id'];
    const bodyMessage = typeof data === 'string' && data.length > 0
      ? data
      : data?.message
        ? `${data.message}`
        : undefined;

    if (!status) {
      const url = axErr.config?.baseURL || axErr.config?.url || '';
      return networkError(
        axErr.message || `Cannot connect to ${url}`,
        axErr,
      );
    }

    if (status === 401) return authError(bodyMessage || 'Authentication required', 401);
    if (status === 403) return authError(bodyMessage || 'Access denied', 403);
    if (status === 404) {
      return new AppError({
        code: 'NOT_FOUND',
        message: bodyMessage || 'Resource not found',
        statusCode: 404,
      });
    }
    if (status === 409) return conflictError(bodyMessage || 'Conflict — resource already exists or state mismatch');
    if (status === 429) {
      const retryAfter = axErr.response?.headers?.['retry-after'];
      const retryMs = retryAfter ? parseInt(retryAfter, 10) * 1000 : undefined;
      return rateLimitError(retryMs);
    }
    if (status >= 500) return serverError(bodyMessage || `Server error (${status})`, status, correlationId);

    let detail = '';
    if (data && status >= 400) {
      try { detail = typeof data === 'object' ? JSON.stringify(data) : String(data); } catch { }
    }
    return new AppError({
      code: 'UNKNOWN',
      message: bodyMessage || `API returned ${status} ${axErr.response?.statusText || ''}${detail ? ` — ${detail}` : ''}`,
      statusCode: status,
    });
  }

  if (err instanceof Error) {
    return new AppError({ code: 'UNKNOWN', message: err.message, cause: err });
  }
  return new AppError({ code: 'UNKNOWN', message: String(err) });
}

export const GUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function extractLookupName(item: unknown, preferredKeys: string[]): string | undefined {
  if (typeof item === 'string') {
    const value = item.trim();
    return value || undefined;
  }

  if (!item || typeof item !== 'object') return undefined;

  const record = item as Record<string, unknown>;
  const candidateKeys = [...preferredKeys, 'Name', 'name', 'accountName', 'organizationName', 'projectName', 'repositoryName', 'repoName'];
  for (const key of candidateKeys) {
    const value = record[key];
    if (typeof value === 'string' && value.trim()) {
      return value.trim();
    }
  }

  return undefined;
}

export function normalizeLookupList(data: unknown, preferredKeys: string[]): string[] {
  const items = Array.isArray(data)
    ? data
    : Array.isArray((data as { Results?: unknown[] } | undefined)?.Results)
      ? (data as { Results: unknown[] }).Results
      : [];

  return Array.from(new Set(items
    .map(item => extractLookupName(item, preferredKeys))
    .filter((value): value is string => Boolean(value))));
}

export class HttpTransport {
  readonly http: AxiosInstance;
  private idCache = new Map<string, string>();
  private getTokenFn?: () => Promise<string>;

  constructor(options: HttpApiClientOptions) {
    this.http = axios.create({
      baseURL: options.baseUrl.replace(/\/+$/, '') + '/api/appOnboarding',
      timeout: 120000,
      headers: { 'Content-Type': 'application/json' },
    });

    if (options.getToken && !options.skipAuth) {
      this.getTokenFn = options.getToken;
      const getToken = options.getToken;
      this.http.interceptors.request.use(async (req) => {
        const token = await getToken();
        req.headers.Authorization = `Bearer ${token}`;
        return req;
      });
    }
  }

  async get<T = any>(url: string, params?: Record<string, any>): Promise<T> {
    return withRetry(async () => {
      try {
        const { data } = await this.http.get<T>(url, { params });
        return data;
      } catch (err) {
        throw extractError(err);
      }
    });
  }

  async post<T = any>(url: string, data?: any, config?: AxiosRequestConfig): Promise<T> {
    return withRetry(async () => {
      try {
        const response = await this.http.post<T>(url, data, config);
        return response.data;
      } catch (err) {
        throw extractError(err);
      }
    });
  }

  async resolveId(id: string): Promise<string> {
    if (this.idCache.has(id)) return this.idCache.get(id)!;
    if (!GUID_RE.test(id)) return id;

    try {
      await this.get('/GetAppOnboardingStatus', {
        applicationIdentifier: id,
      });
      this.idCache.set(id, id);
      return id;
    } catch {
    }

    try {
      const data = await this.get<any>(`${this.baseUrlFor('/api/substrateMcp')}/GetApplicationByAppId`, {
        appId: id,
      });
      const identifier = data?.ApplicationIdentifier || data?.Identifier;
      if (identifier) {
        this.idCache.set(id, identifier);
        return identifier;
      }
    } catch {
    }

    return id;
  }

  async getEmailFromToken(): Promise<string | undefined> {
    if (!this.getTokenFn) return undefined;
    try {
      const token = await this.getTokenFn();
      const parts = token.split('.');
      if (parts.length < 2) return undefined;
      const payload = JSON.parse(Buffer.from(parts[1], 'base64').toString('utf-8'));
      return payload.upn || payload.email || payload.preferred_username || undefined;
    } catch {
      return undefined;
    }
  }

  normalizeLookupList(data: unknown, preferredKeys: string[]): string[] {
    return normalizeLookupList(data, preferredKeys);
  }

  baseUrlFor(apiPath: string): string {
    return this.http.defaults.baseURL!.replace(/\/api\/appOnboarding$/, apiPath);
  }
}
