#!/usr/bin/env npx tsx
/**
 * 交互式 REPL — 你可以自己输入 devx app 命令，Mock 数据在整个会话中持续保留。
 *
 * Usage:  npx tsx repl.ts
 *
 * 示例命令:
 *   create MyApp --model B2 --description "test" --non-interactive
 *   status <id>
 *   list
 *   configure basic-info <id> --description "xxx" --scenario "xxx" --non-interactive
 *   rings <id>
 *   next <id> --dry-run
 *   help
 *   exit
 */

import { Command } from 'commander';
import * as readline from 'node:readline';
import { MockApiClient } from './src/api/mock-client.js';
import { registerCreateCommand } from './src/commands/create.js';
import { registerStatusCommand } from './src/commands/status.js';
import { registerListCommand } from './src/commands/list.js';
import { registerConfigureCommand } from './src/commands/configure/index.js';
import { registerUploadDocCommand } from './src/commands/upload-doc.js';
import { registerGateCommand } from './src/commands/gate/index.js';
import { registerPublishCommand } from './src/commands/publish.js';
import { registerRingsCommand } from './src/commands/rings.js';
import { registerNextCommand } from './src/commands/next.js';
import { registerCloneCommand } from './src/commands/clone.js';

// Single shared mock client — data persists across commands
const api = new MockApiClient();

function makeCli() {
  const program = new Command();
  program
    .name('devx app')
    .version('0.1.0')
    .option('--format <format>', 'Output format: text | json | table', 'text')
    .option('--non-interactive', 'Non-interactive mode', false)
    .option('--verbose', 'Verbose', false);

  registerCreateCommand(program, api);
  registerStatusCommand(program, api);
  registerListCommand(program, api);
  registerConfigureCommand(program, api);
  registerUploadDocCommand(program, api);
  registerGateCommand(program, api);
  registerPublishCommand(program, api);
  registerRingsCommand(program, api);
  registerNextCommand(program, api);
  registerCloneCommand(program, api);

  program.exitOverride();
  return program;
}

async function executeCommand(input: string) {
  const args = input.match(/(?:[^\s"]+|"[^"]*")/g) || [];
  // Strip surrounding quotes from each arg
  const cleanArgs = args.map(a => a.replace(/^"(.*)"$/, '$1'));

  const program = makeCli();
  try {
    await program.parseAsync(['node', 'devx', ...cleanArgs]);
  } catch (e: any) {
    if (e.code === 'commander.helpDisplayed') {
      // help was printed, that's fine
    } else if (e.code === 'commander.unknownCommand') {
      console.log(`未知命令。输入 help 查看可用命令。`);
    } else {
      console.error(`Error: ${e.message || e}`);
    }
  }
}

function printWelcome() {
  console.log('');
  console.log('\x1b[1;36m╔══════════════════════════════════════════════════════╗\x1b[0m');
  console.log('\x1b[1;36m║   DevX App Onboarding CLI — 交互式测试环境            ║\x1b[0m');
  console.log('\x1b[1;36m╚══════════════════════════════════════════════════════════╝\x1b[0m');
  console.log('');
  console.log('\x1b[2m  Mock 数据在整个会话中持续保留，你可以逐步操作。\x1b[0m');
  console.log('\x1b[2m  输入命令时不需要加 "devx app" 前缀。\x1b[0m');
  console.log('\x1b[1;31m  ⚠ 所有命令请加 --non-interactive，否则交互式提示会导致退出！\x1b[0m');
  console.log('');
  console.log('\x1b[33m  📝 完整测试流程:\x1b[0m');
  console.log('');
  console.log('  \x1b[1m第一步: 创建应用\x1b[0m');
  console.log('    create MyApp --model B2 --description "my test app" --non-interactive');
  console.log('');
  console.log('  \x1b[1m第二步: 查看状态/列表\x1b[0m');
  console.log('    list');
  console.log('    status <ID>');
  console.log('');
  console.log('  \x1b[1m第三步: 配置 (5步，顺序随意)\x1b[0m');
  console.log('    configure basic-info <ID> --description "desc" --scenario "email" --non-interactive');
  console.log('    configure team-service <ID> --service-tree-id a1b2c3d4-e5f6-7890-abcd-ef1234567890 --icm-team DevX-Platform-Oncall --non-interactive');
  console.log('    configure runtime <ID> --model B2 --non-interactive');
  console.log('    configure repo <ID> --org DevX --project Substrate --repo my-repo --non-interactive');
  console.log('    upload-doc <ID> --file ./package.json --non-interactive');
  console.log('');
  console.log('  \x1b[1m第四步: 审核 & 发布\x1b[0m');
  console.log('    rings <ID>');
  console.log('    gate submit <ID> --ring SDFV2 --gate DesignReview --url https://example.com --non-interactive');
  console.log('    publish <ID> --ring SDFV2 --non-interactive');
  console.log('');
  console.log('\x1b[2m  输入 help 查看所有命令，输入 exit 退出。\x1b[0m');
  console.log('');
}

async function main() {
  printWelcome();

  const rl = readline.createInterface({
    input: process.stdin,
    output: process.stdout,
    prompt: '\x1b[1;32mdevx app>\x1b[0m ',
  });

  rl.prompt();

  rl.on('line', async (line) => {
    const input = line.trim();

    if (!input) {
      rl.prompt();
      return;
    }

    if (input === 'exit' || input === 'quit' || input === 'q') {
      console.log('\n👋 再见！\n');
      process.exit(0);
    }

    await executeCommand(input);
    console.log(''); // blank line for readability
    rl.prompt();
  });

  rl.on('close', () => {
    console.log('\n👋 再见！\n');
    process.exit(0);
  });
}

main();
