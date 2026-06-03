/**
 * Layered configuration manager for the CLI.
 *
 * Resolution priority (highest wins):
 *   1. CLI flags      (--api-url, --env, --skip-auth, etc.)
 *   2. Environment     (DEVX_API_URL, AZURE_TENANT_ID, etc.)
 *   3. Project config  (.devxrc.json in cwd)
 *   4. User config     (~/.config/devx-app/config.json)
 *   5. Built-in defaults
 *
 * Every resolved value carries its source so `config explain` can show
 * where each setting came from — invaluable for debugging.
 */

import * as fs from 'node:fs';
import * as path from 'node:path';

// ───── Types ─────

export type ConfigSource = 'default' | 'user' | 'project' | 'env' | 'cli';

export interface ResolvedValue<T> {
  value: T;
  source: ConfigSource;
}

export interface ResolvedConfig {
  apiUrl: ResolvedValue<string>;
  env: ResolvedValue<Environment>;
  mock: ResolvedValue<boolean>;
  skipAuth: ResolvedValue<boolean>;
  tenantId: ResolvedValue<string>;
  clientId: ResolvedValue<string>;
  apiScope: ResolvedValue<string>;
  authFlow: ResolvedValue<AuthFlow>;
  tlsRejectUnauthorized: ResolvedValue<boolean>;
}

export type Environment = 'local' | 'ppe' | 'prod';
export type AuthFlow = 'az-cli' | 'device-code' | 'browser';

export interface CliFlags {
  apiUrl?: string;
  env?: string;
  mock?: boolean;
  skipAuth?: boolean;
}

/** Shape of .devxrc.json or ~/.config/devx-app/config.json */
interface ConfigFile {
  apiUrl?: string;
  env?: string;
  tenantId?: string;
  clientId?: string;
  apiScope?: string;
  authFlow?: string;
}

// ───── Constants ─────

const ENV_URLS: Record<Environment, string> = {
  local: 'https://localhost:44391',
  ppe:   'https://substratedevcenterbackendppe.devx.trafficmanager.net',
  prod:  'https://substratedevcenterbackend.devx.trafficmanager.net',
};

const DEFAULTS = {
  env: 'ppe' as Environment,
  authFlow: 'az-cli' as AuthFlow,
  tenantId: '72f988bf-86f1-41af-91ab-2d7cd011db47',          // Microsoft tenant
  clientId: 'aebc6443-996d-45c2-90f0-388ff96faa56',          // VS Code client
  appId:    '063668af-a7b2-485d-bcb5-bb4bc5663545',          // DevCenter app
};

const PROJECT_CONFIG_FILE = '.devxrc.json';
const USER_CONFIG_DIR = path.join(
  process.env.HOME || process.env.USERPROFILE || '~',
  '.config',
  'devx-app',
);
const USER_CONFIG_FILE = 'config.json';

// ───── Config Manager ─────

export class ConfigManager {
  private userConfig: ConfigFile = {};
  private projectConfig: ConfigFile = {};

  /** Load config files from disk (call once at startup) */
  load(): void {
    this.userConfig = this.readJsonFile(
      path.join(USER_CONFIG_DIR, USER_CONFIG_FILE),
    );
    this.projectConfig = this.readJsonFile(
      path.join(process.cwd(), PROJECT_CONFIG_FILE),
    );
  }

  /** Resolve all config values with full priority chain */
  resolve(cliFlags: CliFlags = {}): ResolvedConfig {
    const env = this.resolveEnv(cliFlags);
    const apiUrl = this.resolveApiUrl(cliFlags, env);
    const mock = this.resolveBool('mock', cliFlags.mock, undefined);
    const skipAuth = this.resolveBool('skipAuth', cliFlags.skipAuth, 'SKIP_AUTH');

    return {
      env,
      apiUrl,
      mock,
      skipAuth,
      tenantId: this.resolveString('tenantId', undefined, 'AZURE_TENANT_ID', DEFAULTS.tenantId),
      clientId: this.resolveString('clientId', undefined, 'AZURE_CLIENT_ID', DEFAULTS.clientId),
      apiScope: this.resolveString('apiScope', undefined, 'API_SCOPE', `${DEFAULTS.appId}/.default`),
      authFlow: this.resolveAuthFlow(),
      tlsRejectUnauthorized: this.resolveTls(env.value),
    };
  }

  /** Human-readable explanation of where each setting comes from */
  explain(config: ResolvedConfig): string {
    const lines: string[] = ['Configuration:'];
    const entries: [string, ResolvedValue<unknown>][] = [
      ['Environment', config.env],
      ['API URL', config.apiUrl],
      ['Mock mode', config.mock],
      ['Skip auth', config.skipAuth],
      ['Tenant ID', config.tenantId],
      ['Client ID', config.clientId],
      ['API scope', config.apiScope],
      ['Auth flow', config.authFlow],
      ['TLS verify', config.tlsRejectUnauthorized],
    ];

    for (const [label, rv] of entries) {
      const sourceTag = this.sourceLabel(rv.source);
      lines.push(`  ${label.padEnd(16)} ${String(rv.value).padEnd(56)} ${sourceTag}`);
    }
    return lines.join('\n');
  }

  /** Get the user config directory path */
  get userConfigDir(): string {
    return USER_CONFIG_DIR;
  }

  /** Get the project config file path */
  get projectConfigPath(): string {
    return path.join(process.cwd(), PROJECT_CONFIG_FILE);
  }

  /** Get available environment names */
  get environments(): string[] {
    return Object.keys(ENV_URLS);
  }

  /** Get URL for an environment name */
  getEnvUrl(env: Environment): string {
    return ENV_URLS[env];
  }

  // ───── Private resolution helpers ─────

  private resolveEnv(cliFlags: CliFlags): ResolvedValue<Environment> {
    if (cliFlags.env) {
      const env = cliFlags.env.toLowerCase();
      if (env in ENV_URLS) return { value: env as Environment, source: 'cli' };
    }

    const envVar = process.env.DEVX_ENV?.toLowerCase();
    if (envVar && envVar in ENV_URLS) return { value: envVar as Environment, source: 'env' };

    if (this.projectConfig.env && this.projectConfig.env in ENV_URLS)
      return { value: this.projectConfig.env as Environment, source: 'project' };

    if (this.userConfig.env && this.userConfig.env in ENV_URLS)
      return { value: this.userConfig.env as Environment, source: 'user' };

    return { value: DEFAULTS.env, source: 'default' };
  }

  private resolveApiUrl(cliFlags: CliFlags, env: ResolvedValue<Environment>): ResolvedValue<string> {
    // --api-url has highest priority
    if (cliFlags.apiUrl) return { value: cliFlags.apiUrl, source: 'cli' };

    // DEVX_API_URL env var
    if (process.env.DEVX_API_URL) return { value: process.env.DEVX_API_URL, source: 'env' };

    // Project config
    if (this.projectConfig.apiUrl) return { value: this.projectConfig.apiUrl, source: 'project' };

    // User config
    if (this.userConfig.apiUrl) return { value: this.userConfig.apiUrl, source: 'user' };

    // Derive from resolved environment
    return { value: ENV_URLS[env.value], source: env.source };
  }

  private resolveString(
    key: keyof ConfigFile,
    cliValue: string | undefined,
    envKey: string | undefined,
    defaultValue: string,
  ): ResolvedValue<string> {
    if (cliValue) return { value: cliValue, source: 'cli' };
    if (envKey && process.env[envKey]) return { value: process.env[envKey]!, source: 'env' };
    if (this.projectConfig[key]) return { value: this.projectConfig[key] as string, source: 'project' };
    if (this.userConfig[key]) return { value: this.userConfig[key] as string, source: 'user' };
    return { value: defaultValue, source: 'default' };
  }

  private resolveBool(
    _key: string,
    cliValue: boolean | undefined,
    envKey: string | undefined,
  ): ResolvedValue<boolean> {
    if (cliValue !== undefined) return { value: cliValue, source: 'cli' };
    if (envKey && process.env[envKey]) {
      return { value: process.env[envKey]!.toLowerCase() === 'true', source: 'env' };
    }
    return { value: false, source: 'default' };
  }

  private resolveAuthFlow(): ResolvedValue<AuthFlow> {
    const envVal = process.env.AUTH_FLOW;
    if (envVal && ['az-cli', 'device-code', 'browser'].includes(envVal)) {
      return { value: envVal as AuthFlow, source: 'env' };
    }
    if (this.projectConfig.authFlow && ['az-cli', 'device-code', 'browser'].includes(this.projectConfig.authFlow)) {
      return { value: this.projectConfig.authFlow as AuthFlow, source: 'project' };
    }
    if (this.userConfig.authFlow && ['az-cli', 'device-code', 'browser'].includes(this.userConfig.authFlow)) {
      return { value: this.userConfig.authFlow as AuthFlow, source: 'user' };
    }
    return { value: DEFAULTS.authFlow, source: 'default' };
  }

  private resolveTls(env: Environment): ResolvedValue<boolean> {
    // PPE uses self-signed certs → disable TLS verification
    // Production always verifies TLS
    if (env === 'ppe' || env === 'local') {
      return { value: false, source: 'default' };
    }
    return { value: true, source: 'default' };
  }

  private sourceLabel(source: ConfigSource): string {
    switch (source) {
      case 'cli':     return '(from: CLI flag)';
      case 'env':     return '(from: env var)';
      case 'project': return '(from: .devxrc.json)';
      case 'user':    return '(from: ~/.config/devx-app/config.json)';
      case 'default': return '(built-in default)';
    }
  }

  private readJsonFile(filePath: string): ConfigFile {
    try {
      if (fs.existsSync(filePath)) {
        const content = fs.readFileSync(filePath, 'utf-8');
        return JSON.parse(content) as ConfigFile;
      }
    } catch {
      // Silently ignore malformed config files
    }
    return {};
  }
}
