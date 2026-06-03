#!/usr/bin/env node

import { Command } from 'commander';
import { MockApiClient } from './adapters/api/mock-client.js';
import { HttpApiClient } from './adapters/api/http-client.js';
import type { IApiClient } from './ports/api-client.js';
import { AzureAuthProvider } from './adapters/auth/azure-auth.js';
import { ConfigManager } from './config/index.js';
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
import { registerDoctorCommand } from './commands/doctor.js';

const program = new Command();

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

// ── Parse CLI flags early to determine client mode ──
const rawArgs = process.argv.slice(2);
const cliFlags = {
  apiUrl: (() => { const i = rawArgs.indexOf('--api-url'); return i >= 0 ? rawArgs[i + 1] : undefined; })(),
  env: (() => { const i = rawArgs.indexOf('--env'); return i >= 0 ? rawArgs[i + 1] : undefined; })(),
  mock: rawArgs.includes('--mock'),
  skipAuth: rawArgs.includes('--skip-auth'),
};

// ── Layered config resolution ──
const configManager = new ConfigManager();
configManager.load();
const config = configManager.resolve(cliFlags);

// Validate environment name
if (cliFlags.env && !configManager.environments.includes(cliFlags.env.toLowerCase())) {
  console.error(`Unknown env "${cliFlags.env}". Valid: ${configManager.environments.join(', ')}`);
  process.exit(1);
}

// Apply TLS setting
if (!config.tlsRejectUnauthorized.value) {
  process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';
}

// ── Auth provider (null in mock mode) ──
const auth = (!config.mock.value && !config.skipAuth.value)
  ? new AzureAuthProvider({
      tenantId: config.tenantId.value,
      clientId: config.clientId.value,
      scopes: [config.apiScope.value],
      flow: config.authFlow.value,
    })
  : null;

// ── API client ──
const api: IApiClient = config.mock.value
  ? new MockApiClient()
  : new HttpApiClient({
      baseUrl: config.apiUrl.value,
      getToken: auth ? () => auth.getToken() : undefined,
      skipAuth: config.skipAuth.value || !auth,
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
registerDoctorCommand(program, auth, configManager, config);

// ── Config introspection command ──
const configCmd = program
  .command('config')
  .description('Show resolved configuration and value sources');

configCmd
  .command('show')
  .description('Display current resolved configuration with sources')
  .action(() => {
    console.log(configManager.explain(config));
    console.log();
    console.log(`  Project config:  ${configManager.projectConfigPath}`);
    console.log(`  User config:     ${configManager.userConfigDir}`);
  });

configCmd
  .command('path')
  .description('Show config file paths')
  .action(() => {
    console.log(`Project: ${configManager.projectConfigPath}`);
    console.log(`User:    ${configManager.userConfigDir}`);
  });

// Error handling
program.exitOverride();

async function main() {
  try {
    // Show mode info when --verbose is used
    if (rawArgs.includes('--verbose')) {
      console.log(configManager.explain(config));
    }
    await program.parseAsync(process.argv);
  } catch (err: any) {
    if (err.code !== 'commander.helpDisplayed' && err.code !== 'commander.version') {
      // Errors are already handled in individual commands
    }
  }
}

main();
