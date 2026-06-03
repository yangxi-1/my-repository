#!/usr/bin/env node
import { Command } from 'commander';
import { MockApiClient } from './api/mock-client.js';
import { HttpApiClient } from './api/http-client.js';
import { AzureAuthProvider } from './auth/azure-auth.js';
import { registerCreateCommand } from './commands/create.js';
import { registerStatusCommand } from './commands/status.js';
import { registerConfigureCommand } from './commands/configure/index.js';
import { registerUploadDocCommand } from './commands/upload-doc.js';
import { registerGateCommand } from './commands/gate/index.js';
import { registerPublishCommand } from './commands/publish.js';
import { registerRingsCommand } from './commands/rings.js';
import { registerWatchCommand } from './commands/watch.js';
import { registerNextCommand } from './commands/next.js';
import { registerCloneCommand } from './commands/clone.js';
import { registerLoginCommand } from './commands/auth/index.js';
import { registerWizardCommand } from './commands/wizard.js';
import { registerAdvanceCommand } from './commands/advance.js';
const program = new Command();
const DEFAULT_API_URL = 'https://substratedevcenterbackendppe.devx.trafficmanager.net';
// ── Environment URL mapping ──
const ENV_URLS = {
    local: 'https://localhost:44391',
    ppe: 'https://substratedevcenterbackendppe.devx.trafficmanager.net',
    prod: 'https://substratedevcenterbackend.devx.trafficmanager.net',
};
program
    .name('devx app')
    .description('CLI for onboarding Substrate applications to the M365 ecosystem')
    .version('0.1.0')
    .option('--format <format>', 'Output format: text | json | table', 'text')
    .option('--non-interactive', 'Fail fast if required input missing; never prompt', false)
    .option('--verbose', 'Show raw API request/response for debugging', false)
    .option('--mock', 'Use in-memory mock API instead of real backend', false)
    .option('--env <env>', 'Target environment: local | ppe | prod', 'ppe')
    .option('--api-url <url>', 'Backend API base URL (overrides --env)')
    .option('--skip-auth', 'Skip Azure AD authentication (for local testing without auth)', false);
// ── Parse flags early to determine client mode ──
const rawArgs = process.argv.slice(2);
const useMock = rawArgs.includes('--mock');
const skipAuth = rawArgs.includes('--skip-auth');
const apiUrlIdx = rawArgs.indexOf('--api-url');
const envIdx = rawArgs.indexOf('--env');
// Priority: --api-url > --env > DEVX_API_URL env var > default (ppe)
let apiUrl;
if (apiUrlIdx >= 0) {
    apiUrl = rawArgs[apiUrlIdx + 1];
}
else if (envIdx >= 0) {
    const envName = rawArgs[envIdx + 1]?.toLowerCase();
    apiUrl = ENV_URLS[envName] || ENV_URLS.local;
    if (!ENV_URLS[envName]) {
        console.error(`Unknown env "${envName}". Valid: ${Object.keys(ENV_URLS).join(', ')}`);
        process.exit(1);
    }
    // Auto-disable TLS check for PPE (self-signed cert)
    if (envName === 'ppe') {
        process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';
    }
}
else {
    apiUrl = process.env.DEVX_API_URL || DEFAULT_API_URL;
    // Default is PPE, auto-disable TLS check (self-signed cert)
    if (!process.env.DEVX_API_URL) {
        process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';
    }
}
// ── Auth provider (null in mock mode) ──
// ── Auth config (aligned with DevXMcpServer's LocalAadTokenProvider) ──
const MSFT_TENANT_ID = '72f988bf-86f1-41af-91ab-2d7cd011db47';
const VSCODE_CLIENT_ID = 'aebc6443-996d-45c2-90f0-388ff96faa56';
const DEVCENTER_APP_ID = '063668af-a7b2-485d-bcb5-bb4bc5663545';
const tenantId = process.env.AZURE_TENANT_ID || MSFT_TENANT_ID;
const clientId = process.env.AZURE_CLIENT_ID || VSCODE_CLIENT_ID;
const apiScope = process.env.API_SCOPE || `${DEVCENTER_APP_ID}/.default`;
const authFlow = process.env.AUTH_FLOW ?? 'az-cli';
const hasAuthConfig = !!(tenantId && clientId && apiScope);
const auth = (!useMock && !skipAuth && hasAuthConfig)
    ? new AzureAuthProvider({ tenantId, clientId, scopes: [apiScope], flow: authFlow })
    : null;
// ── API client ──
const api = useMock
    ? new MockApiClient()
    : new HttpApiClient({
        baseUrl: apiUrl,
        getToken: auth ? () => auth.getToken() : undefined,
        skipAuth: skipAuth || !auth,
    });
// Register all commands
registerCreateCommand(program, api);
registerStatusCommand(program, api);
registerConfigureCommand(program, api);
registerUploadDocCommand(program, api);
registerGateCommand(program, api);
registerPublishCommand(program, api);
registerRingsCommand(program, api);
registerWatchCommand(program, api);
registerNextCommand(program, api);
registerCloneCommand(program, api);
registerLoginCommand(program, auth);
registerWizardCommand(program, api);
registerAdvanceCommand(program, api);
// Error handling
program.exitOverride();
async function main() {
    try {
        // Show mode info when --verbose is used
        if (rawArgs.includes('--verbose')) {
            const mode = useMock ? 'MOCK' : 'HTTP';
            const authStatus = auth ? 'Azure AD' : (skipAuth ? 'SKIPPED' : 'NOT CONFIGURED');
            console.log(`[verbose] Mode: ${mode} | API: ${apiUrl} | Auth: ${authStatus}`);
        }
        await program.parseAsync(process.argv);
    }
    catch (err) {
        if (err.code !== 'commander.helpDisplayed' && err.code !== 'commander.version') {
            // Errors are already handled in individual commands
        }
    }
}
main();
//# sourceMappingURL=index.js.map