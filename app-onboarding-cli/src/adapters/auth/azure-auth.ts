import {
  AzureCliCredential,
  DeviceCodeCredential,
  InteractiveBrowserCredential,
  type TokenCredential,
  type AccessToken,
} from '@azure/identity';
import * as fs from 'node:fs';
import * as fsp from 'node:fs/promises';
import * as path from 'node:path';
import { authError } from '../../domain/errors.js';

const TOKEN_CACHE_DIR = path.join(
  process.env.HOME || process.env.USERPROFILE || '~',
  '.config',
  'devx-app'
);
const TOKEN_CACHE_FILE = path.join(TOKEN_CACHE_DIR, 'token-cache.json');

interface TokenCacheEntry {
  token: string;
  expiresOnTimestamp: number;
}

export interface AuthConfig {
  tenantId: string;
  clientId: string;
  scopes: string[];
  flow?: 'az-cli' | 'device-code' | 'browser';
}

/**
 * Azure AD auth provider for CLI.
 * Default flow: az-cli (reuses `az login` session — most reliable for Microsoft internal apps).
 * Fallbacks: device-code (headless), browser (interactive).
 */
export class AzureAuthProvider {
  private credential: TokenCredential | null = null;
  private cachedToken: AccessToken | null = null;

  constructor(private readonly config: AuthConfig) {}

  async getToken(): Promise<string> {
    if (this.isTokenValid(this.cachedToken)) {
      return this.cachedToken.token;
    }

    const diskToken = await this.loadCachedToken();
    if (diskToken) {
      this.cachedToken = diskToken;
      return diskToken.token;
    }

    const credential = this.getCredential();

    let token: AccessToken | null;
    try {
      token = await credential.getToken(this.config.scopes);
    } catch (error) {
      throw this.toAuthError(error);
    }

    if (!token) {
      throw this.toAuthError('no token returned');
    }

    this.cachedToken = token;
    await this.persistToken(token);
    return token.token;
  }

  async isAuthenticated(): Promise<boolean> {
    try {
      await this.getToken();
      return true;
    } catch {
      return false;
    }
  }

  async login(): Promise<void> {
    this.credential = null;
    this.cachedToken = null;
    const flow = this.config.flow || 'az-cli';
    if (flow === 'az-cli') {
      console.log('ℹ️  Using Azure CLI auth. Run "az login" if not already logged in.');
    }
    await this.getToken();
  }

  async logout(): Promise<void> {
    this.credential = null;
    this.cachedToken = null;
    await fsp.rm(TOKEN_CACHE_FILE, { force: true });
  }

  private isTokenValid(token: AccessToken | null | undefined): token is AccessToken {
    return Boolean(token && token.expiresOnTimestamp > Date.now() + 5 * 60 * 1000);
  }

  private async loadCachedToken(): Promise<AccessToken | null> {
    try {
      const raw = await fsp.readFile(TOKEN_CACHE_FILE, 'utf8');
      const parsed = JSON.parse(raw) as Partial<TokenCacheEntry>;
      if (typeof parsed.token !== 'string' || typeof parsed.expiresOnTimestamp !== 'number') {
        return null;
      }

      const token: AccessToken = {
        token: parsed.token,
        expiresOnTimestamp: parsed.expiresOnTimestamp,
      };
      return this.isTokenValid(token) ? token : null;
    } catch {
      return null;
    }
  }

  private async persistToken(token: AccessToken): Promise<void> {
    await fsp.mkdir(TOKEN_CACHE_DIR, { recursive: true });
    fs.writeFileSync(
      TOKEN_CACHE_FILE,
      JSON.stringify({
        token: token.token,
        expiresOnTimestamp: token.expiresOnTimestamp,
      }),
      { encoding: 'utf8', mode: 0o600 },
    );
  }

  private toAuthError(error: unknown) {
    const detail = error instanceof Error ? error.message : String(error);
    const appErr = authError(`Failed to acquire token — ${detail}`, undefined);
    if ((this.config.flow || 'az-cli') === 'az-cli') {
      appErr.suggestions.push('Run "az login" first');
    }
    return appErr;
  }

  private getCredential(): TokenCredential {
    if (this.credential) return this.credential;

    const { tenantId, clientId, flow = 'az-cli' } = this.config;

    if (flow === 'az-cli') {
      this.credential = new AzureCliCredential({ tenantId });
    } else if (flow === 'browser') {
      this.credential = new InteractiveBrowserCredential({
        tenantId,
        clientId,
        redirectUri: 'http://localhost:44328',
      });
    } else {
      this.credential = new DeviceCodeCredential({
        tenantId,
        clientId,
        userPromptCallback: (info) => {
          console.log('\n🔐 Authentication required:');
          console.log(`   ${info.message}\n`);
        },
      });
    }

    return this.credential;
  }
}
