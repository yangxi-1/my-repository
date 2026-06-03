import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../utils/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { EXIT_INPUT_ERROR, EXIT_STATE_VIOLATION } from '../../utils/exit-codes.js';
import { promptInput, promptSelectFromList, promptConfirm } from '../../ui/prompts.js';
/** Gate-specific guidance for assessment URLs */
const GATE_URL_HINTS = {
    DesignReview: {
        label: 'What changes would you like to make to your service?',
        hint: 'Describe the changes you want to make (this message goes to the admin team)',
        required: true,
    },
    SecurityReview: {
        label: 'Security assessment URL',
        hint: 'Link to your TARA/security assessment (e.g. https://aka.ms/tara)',
        required: true,
    },
    PrivacyReview: {
        label: 'Privacy assessment URL',
        hint: 'Link to your privacy assessment/CELA review (e.g. https://aka.ms/privacy)',
        required: true,
    },
    ComplianceReview: {
        label: 'Compliance assessment URL',
        hint: 'Link to your compliance review document',
        required: true,
    },
    NetworkReview: {
        label: 'Network assessment URL (optional)',
        hint: 'Link to network topology/assessment document',
        required: false,
    },
};
export function registerGateSubmitCommand(parent, api, program) {
    const cmd = parent
        .command('submit')
        .description('Submit a review gate completion')
        .argument('<id>', 'App ID or Identifier')
        .option('--ring <name>', 'Target ring name (required for B2)')
        .option('--gate <name>', 'Gate name (single mode)')
        .option('--url <url>', 'Assessment/review URL')
        .option('--description <text>', 'Description of changes (for DesignReview)')
        .option('--virtual-directory <path>', 'Virtual directory path (optional for NetworkReview)')
        .option('--access-internet', 'App accesses internet (NetworkReview)')
        .option('--access-azure', 'App accesses Azure (NetworkReview)')
        .option('--accessed-from-external', 'App accessed from external (NetworkReview)')
        .option('--batch', 'Batch mode: accepts GateName=URL pairs as extra args')
        .option('--watch-gate', 'Poll until gate is approved')
        .allowUnknownOption(true);
    addGlobalOptions(cmd);
    cmd.action(async (id, opts, command) => {
        const globalOpts = getGlobalOptions(program);
        const ring = opts.ring;
        const batch = opts.batch;
        if (batch) {
            // Parse remaining args as GateName=URL pairs
            const extraArgs = command.args.slice(1); // skip the id
            const gates = [];
            for (const arg of extraArgs) {
                if (arg.includes('=')) {
                    const [gate, ...urlParts] = arg.split('=');
                    gates.push({ gate: gate, url: urlParts.join('=') });
                }
            }
            if (gates.length === 0) {
                console.error(chalk.red('Error: --batch requires GateName=URL pairs as arguments.'));
                console.error(chalk.dim('Example: devx app gate submit <id> --ring MSIT --batch SecurityReview=https://... PrivacyReview=https://...'));
                process.exit(EXIT_INPUT_ERROR);
            }
            console.log(`Submitting ${gates.length} gates${ring ? ` for ring ${ring}` : ''}...`);
            const results = await api.submitGateBatch(id, { ring, gates });
            let successes = 0;
            let failures = 0;
            for (const r of results) {
                if (r.success) {
                    console.log(`${chalk.green('  ✅')} ${r.gate.padEnd(20)} ${chalk.dim('submitted')}`);
                    successes++;
                }
                else {
                    console.log(`${chalk.red('  ❌')} ${r.gate.padEnd(20)} ${chalk.red(r.error || 'failed')}`);
                    failures++;
                }
            }
            console.log();
            if (failures === 0) {
                console.log(chalk.green(`✅ ${successes}/${results.length} gates submitted${ring ? ` for ${ring}` : ''}`));
            }
            else {
                console.log(chalk.yellow(`⚠️  ${successes}/${results.length} gates submitted, ${failures} failed`));
                if (globalOpts.format !== 'json') {
                    console.log(chalk.dim('Fix and retry failed gates individually.'));
                }
            }
            if (globalOpts.format === 'json') {
                console.log(JSON.stringify({ results }, null, 2));
            }
            if (failures > 0)
                process.exit(EXIT_STATE_VIOLATION);
        }
        else {
            // Single gate mode
            let gate = opts.gate;
            let url = opts.url;
            let description = opts.description;
            // Interactive: prompt for gate if not provided
            if (!gate) {
                if (!isInteractive(globalOpts)) {
                    console.error(chalk.red('Error: --gate is required in non-interactive mode. Use --batch for multiple gates.'));
                    process.exit(EXIT_INPUT_ERROR);
                }
                gate = await promptSelectFromList('Select gate to submit:', [
                    { value: 'DesignReview', name: 'DesignReview    — Describe changes to your service' },
                    { value: 'SecurityReview', name: 'SecurityReview  — Security assessment (TARA)' },
                    { value: 'PrivacyReview', name: 'PrivacyReview   — Privacy/CELA assessment' },
                    { value: 'NetworkReview', name: 'NetworkReview   — Network access review' },
                ]);
            }
            // DesignReview uses description (not URL)
            if (gate === 'DesignReview') {
                if (!description) {
                    if (!isInteractive(globalOpts)) {
                        console.error(chalk.red('Error: --description is required for DesignReview.'));
                        console.error(chalk.dim('  Describe the changes you want to make to your service.'));
                        process.exit(EXIT_INPUT_ERROR);
                    }
                    const hint = GATE_URL_HINTS[gate];
                    console.log(chalk.dim(`  💡 ${hint.hint}`));
                    description = await promptInput(hint.label);
                    if (!description) {
                        console.error(chalk.red('Error: Description is required for DesignReview.'));
                        process.exit(EXIT_INPUT_ERROR);
                    }
                }
            }
            else if (gate !== 'NetworkReview') {
                // Other gates (Security/Privacy/Compliance) require URL
                if (!url) {
                    if (!isInteractive(globalOpts)) {
                        const hint = GATE_URL_HINTS[gate];
                        console.error(chalk.red(`Error: --url is required for ${gate}.`));
                        if (hint)
                            console.error(chalk.dim(`  Hint: ${hint.hint}`));
                        process.exit(EXIT_INPUT_ERROR);
                    }
                    const hint = GATE_URL_HINTS[gate];
                    if (hint) {
                        console.log(chalk.dim(`  💡 ${hint.hint}`));
                    }
                    url = await promptInput(hint?.label || 'Assessment URL:');
                    if (!url) {
                        console.error(chalk.red('Error: Assessment URL is required for this gate.'));
                        process.exit(EXIT_INPUT_ERROR);
                    }
                }
            }
            // Interactive: prompt for NetworkReview-specific options
            let accessInternet = opts.accessInternet;
            let accessAzure = opts.accessAzure;
            let accessedFromExternal = opts.accessedFromExternal;
            let virtualDirectory = opts.virtualDirectory;
            if (gate === 'NetworkReview' && isInteractive(globalOpts)) {
                console.log();
                console.log(chalk.bold.cyan('━━━ Network Review ━━━'));
                console.log(chalk.dim('Securing network access is essential for protecting your service.'));
                console.log(chalk.dim('Substrate Networking blocks all outbound internet traffic by default.'));
                console.log(chalk.dim('Substrate WAF blocks all inbound internet traffic by default.'));
                console.log(chalk.dim('Declare your network access needs so approved access can be configured.'));
                console.log();
                // ── Outbound Access ──
                console.log(chalk.bold.yellow('  ┌─ Outbound Access Need'));
                console.log(chalk.dim('  │  Contact: netsec@microsoft.com'));
                console.log();
                if (accessInternet === undefined) {
                    accessInternet = await promptConfirm('  My app needs to access Internet (outside Microsoft) resources?');
                }
                if (accessAzure === undefined) {
                    accessAzure = await promptConfirm('  My app needs to access Azure resources?');
                }
                console.log();
                // ── Inbound Access ──
                console.log(chalk.bold.yellow('  ┌─ Inbound Access Need'));
                console.log(chalk.dim('  │  Contact: cafeddosteam@microsoft.com'));
                console.log();
                if (!virtualDirectory) {
                    console.log(chalk.dim('  │  Service Name (VirtualDirectory): The name used by Cafe to route'));
                    console.log(chalk.dim('  │  requests to your service. For Griffin/IIS services, use the Vdir name.'));
                    console.log(chalk.dim('  │  For native exe, use the first URI section (e.g. "RegX" from /RegX/).'));
                    console.log(chalk.dim('  │  Valid chars: a-z, A-Z, 0-9, dash (-), underscore (_).'));
                    console.log(chalk.dim('  │  Leave blank if your job does not need inbound access (defaults to "/").'));
                    console.log();
                    const vdirInput = await promptInput('  Service name for request routing (VirtualDirectory, optional):');
                    virtualDirectory = vdirInput || '/';
                    if (virtualDirectory !== '/' && !/^[\w-]+$/.test(virtualDirectory)) {
                        console.error(chalk.red('  Error: Invalid service name. Only alphanumeric, dash (-), and underscore (_) allowed.'));
                        process.exit(EXIT_INPUT_ERROR);
                    }
                }
                if (accessedFromExternal === undefined) {
                    console.log();
                    console.log(chalk.dim('  │  External access = requests from outside Torus subscription,'));
                    console.log(chalk.dim('  │  including AAD-auth clients, Outlook/Teams plugins, Azure 3P workloads.'));
                    accessedFromExternal = await promptConfirm('  My app needs to be accessed from external networks?');
                }
                if (!url) {
                    console.log();
                    const optUrl = await promptInput('  Network assessment URL (optional, Enter to skip):');
                    if (optUrl)
                        url = optUrl;
                }
                // ── Summary ──
                console.log();
                console.log(chalk.bold('  ┌─ Summary'));
                console.log(`  │  Outbound - Internet: ${accessInternet ? chalk.green('Yes') : chalk.dim('No')}`);
                console.log(`  │  Outbound - Azure:    ${accessAzure ? chalk.green('Yes') : chalk.dim('No')}`);
                console.log(`  │  Inbound  - External: ${accessedFromExternal ? chalk.green('Yes') : chalk.dim('No')}`);
                console.log(`  │  VirtualDirectory:    ${virtualDirectory === '/' ? chalk.dim('/ (no inbound)') : chalk.cyan(virtualDirectory)}`);
                if (url)
                    console.log(`  │  Assessment URL:     ${chalk.dim(url)}`);
                console.log();
            }
            // Non-interactive: default virtualDirectory to "/" for NetworkReview
            if (gate === 'NetworkReview' && !isInteractive(globalOpts)) {
                if (!virtualDirectory)
                    virtualDirectory = '/';
                if (virtualDirectory !== '/' && !/^[\w-]+$/.test(virtualDirectory)) {
                    console.error(chalk.red('Error: Invalid --virtual-directory. Only alphanumeric, dash (-), underscore (_) allowed.'));
                    process.exit(EXIT_INPUT_ERROR);
                }
            }
            try {
                const result = await api.submitGate(id, {
                    ring, gate, url,
                    description,
                    virtualDirectory,
                    isAccessInternet: accessInternet ?? false,
                    isAccessAzure: accessAzure ?? false,
                    isAccessedFromExternal: accessedFromExternal ?? false,
                });
                if (!result.success) {
                    console.error(chalk.red(`Error: ${result.error}`));
                    process.exit(EXIT_STATE_VIOLATION);
                }
                outputResult({ success: true, gate, ring: ring || 'Azure' }, globalOpts.format, () => {
                    if (gate === 'NetworkReview') {
                        const vdir = virtualDirectory || '/';
                        const lines = [
                            `${chalk.green('✅')} ${chalk.green.bold(`NetworkReview submitted`)}${ring ? ` for ring ${ring}` : ''}`,
                        ];
                        if (accessInternet || accessAzure) {
                            lines.push(chalk.dim(`   📤 Outbound review created → netsec@microsoft.com will review`));
                        }
                        if (accessedFromExternal) {
                            lines.push(chalk.dim(`   📥 Inbound review created  → cafeddosteam@microsoft.com will review`));
                        }
                        lines.push(chalk.dim(`   🔗 VirtualDirectory: ${vdir === '/' ? '/ (no inbound)' : vdir}`));
                        return lines.join('\n');
                    }
                    if (gate === 'DesignReview') {
                        return [
                            `${chalk.green('✅')} ${chalk.green.bold(`DesignReview submitted`)}${ring ? ` for ring ${ring}` : ''}`,
                            description ? `   Description: ${description}` : '',
                        ].filter(Boolean).join('\n');
                    }
                    return [
                        `${chalk.green('✅')} ${chalk.green.bold(`${gate} submitted`)}${ring ? ` for ring ${ring}` : ''}`,
                        url ? `   URL: ${url}` : '',
                    ].filter(Boolean).join('\n');
                });
            }
            catch (err) {
                console.error(chalk.red(`Error: ${err.message || err}`));
                process.exit(EXIT_STATE_VIOLATION);
            }
        }
    });
}
//# sourceMappingURL=submit.js.map