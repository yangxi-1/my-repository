import { Command } from 'commander';
import chalk from 'chalk';
import { addGlobalOptions, getGlobalOptions } from '../runtime/globals.js';
import { ConfigManager } from '../config/index.js';

interface CheckResult {
  name: string;
  status: 'pass' | 'warn' | 'fail';
  message: string;
}

export function registerDoctorCommand(
  program: Command,
  auth: { isAuthenticated: () => Promise<boolean> } | null,
  configManager: ConfigManager,
  resolvedConfig: any,
): void {
  const cmd = program
    .command('doctor')
    .description('Run environment health checks');

  addGlobalOptions(cmd);

  cmd.action(async () => {
    const globalOpts = getGlobalOptions(program);
    const checks: CheckResult[] = [];

    const nodeVersion = process.versions.node;
    const [major] = nodeVersion.split('.').map(Number);
    checks.push({
      name: 'Node.js version',
      status: major >= 18 ? 'pass' : 'fail',
      message: major >= 18
        ? `v${nodeVersion} (>= 18 required)`
        : `v${nodeVersion} — Node.js 18+ required`,
    });

    if (auth) {
      try {
        const ok = await auth.isAuthenticated();
        checks.push({
          name: 'Authentication',
          status: ok ? 'pass' : 'warn',
          message: ok ? 'Authenticated via Azure AD' : 'Not authenticated — run "devx app login"',
        });
      } catch {
        checks.push({
          name: 'Authentication',
          status: 'fail',
          message: 'Auth check failed — run "devx app login"',
        });
      }
    } else {
      checks.push({
        name: 'Authentication',
        status: 'warn',
        message: 'Auth not configured (mock mode or --skip-auth)',
      });
    }

    const apiUrl = resolvedConfig.apiUrl.value;
    try {
      const { default: axios } = await import('axios');
      await axios.get(apiUrl, { timeout: 10000, validateStatus: () => true });
      checks.push({
        name: 'API connectivity',
        status: 'pass',
        message: `${apiUrl} — reachable`,
      });
    } catch (err: any) {
      const reason = err.code === 'ECONNREFUSED' ? 'connection refused'
        : err.code === 'ENOTFOUND' ? 'DNS not found'
        : err.code === 'ETIMEDOUT' ? 'timed out'
        : err.message || 'unknown error';
      checks.push({
        name: 'API connectivity',
        status: 'fail',
        message: `${apiUrl} — ${reason}`,
      });
    }

    const configChecks = [
      { key: 'Environment', value: resolvedConfig.env },
      { key: 'Auth flow', value: resolvedConfig.authFlow },
    ];
    for (const { key, value } of configChecks) {
      checks.push({
        name: `Config: ${key}`,
        status: 'pass',
        message: `${value.value} (${value.source})`,
      });
    }

    const { existsSync } = await import('node:fs');
    const hasProjectConfig = existsSync(configManager.projectConfigPath);
    checks.push({
      name: 'Project config (.devxrc.json)',
      status: hasProjectConfig ? 'pass' : 'warn',
      message: hasProjectConfig
        ? `Found at ${configManager.projectConfigPath}`
        : 'Not found — optional, using defaults',
    });

    if (globalOpts.format === 'json') {
      console.log(JSON.stringify(checks, null, 2));
      return;
    }

    console.log(chalk.bold('\n🏥 Environment Health Check\n'));
    for (const check of checks) {
      const icon = check.status === 'pass' ? chalk.green('✅')
        : check.status === 'warn' ? chalk.yellow('⚠️')
        : chalk.red('❌');
      console.log(`  ${icon} ${check.name.padEnd(28)} ${chalk.dim(check.message)}`);
    }

    const failed = checks.filter(c => c.status === 'fail');
    const warned = checks.filter(c => c.status === 'warn');
    console.log();
    if (failed.length > 0) {
      console.log(chalk.red(`  ${failed.length} check(s) failed — fix before proceeding`));
    } else if (warned.length > 0) {
      console.log(chalk.yellow(`  ${warned.length} warning(s) — check optional items above`));
    } else {
      console.log(chalk.green('  All checks passed! Environment is ready.'));
    }
    console.log();
  });
}
