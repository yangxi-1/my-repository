import chalk from 'chalk';
export function outputResult(data, format, textRenderer) {
    if (format === 'json') {
        console.log(JSON.stringify(data, null, 2));
    }
    else {
        console.log(textRenderer());
    }
}
export function renderStatus(status, format) {
    if (format === 'json') {
        console.log(JSON.stringify(status, null, 2));
        return;
    }
    // Header
    console.log(`${chalk.dim('App:')}         ${status.entityName}`);
    if (status.appId && status.appId !== 'N/A') {
        console.log(`${chalk.dim('App ID:')}      ${status.appId}`);
        console.log(`${chalk.dim('Identifier:')}  ${chalk.dim(status.entityId)}`);
    }
    else {
        console.log(`${chalk.dim('Identifier:')}  ${status.entityId}`);
    }
    console.log(`${chalk.dim('Model:')}       ${status.model}`);
    console.log(`${chalk.dim('Phase:')}       ${status.phase}`);
    console.log(`${chalk.dim('Progress:')}    ${status.overallProgress}`);
    console.log();
    if (status.phase === 'Setup') {
        renderSetupPhase(status);
    }
    else if (status.phase === 'Reviews') {
        renderReviewsPhase(status);
    }
    else if (status.phase === 'Completed') {
        console.log(chalk.green('✅ Onboarding complete! All rings published.'));
    }
}
function renderSetupPhase(status) {
    const completed = status.setup.steps.filter(s => s.status === 'Complete').length;
    const total = status.setup.steps.length;
    console.log(`📋 Setup Steps (${completed}/${total} complete)`);
    for (const step of status.setup.steps) {
        const icon = step.status === 'Complete' ? chalk.green('  ✅') : chalk.dim('  ⬜');
        const name = step.key.padEnd(16);
        const detail = step.status === 'Complete'
            ? ''
            : chalk.dim(`Missing: ${step.missing.join(', ')}`);
        console.log(`${icon} ${name} ${detail}`);
    }
    console.log();
    // Next action recommendation
    if (status.nextAction) {
        const id8 = status.appId && status.appId !== 'N/A' ? status.appId : status.entityId.slice(0, 8);
        const nextCmd = nextActionToCommand(status.nextAction, id8);
        console.log(`${chalk.blue('💡 Recommended:')} ${chalk.white(nextCmd)}`);
    }
}
function renderReviewsPhase(status) {
    if (status.model === 'D') {
        // Model D: single ring, app-level gates
        const ring = status.rings[0];
        if (!ring)
            return;
        const completed = ring.gates.filter(g => g.status === 'Completed').length;
        console.log(`📋 Gates (${completed}/${ring.gates.length} complete)`);
        for (const gate of ring.gates) {
            const icon = gate.status === 'Completed' ? chalk.green('  ✅') : chalk.dim('  ⬜');
            const info = gate.url ? chalk.dim(gate.url) : chalk.dim(gate.status === 'Completed' ? '' : gate.message || 'Not started');
            console.log(`${icon} ${gate.name.padEnd(20)} ${info}`);
        }
        console.log();
        console.log(chalk.dim('ℹ️  Model D: No ring progression — gates are app-level. No --ring flag needed.'));
    }
    else {
        // Model B2: ring progression
        const published = status.rings.filter(r => r.status === 'Published').length;
        console.log(`🔄 Ring Progression (${published}/${status.rings.length})`);
        for (const ring of status.rings.slice(0, 5)) {
            let icon;
            let label;
            if (ring.status === 'Published') {
                icon = chalk.green('  ✅');
                label = chalk.dim('Published');
            }
            else if (ring.status === 'InReview') {
                const done = ring.gates.filter(g => g.status === 'Completed').length;
                icon = chalk.blue('  🔵');
                label = `In Review (${done}/${ring.gates.length} gates)`;
            }
            else {
                icon = chalk.dim('  🔒');
                const blocker = ring.blockedBy.length > 0 ? ring.blockedBy[0].name : '?';
                label = chalk.dim(`Locked (blocked by: ${blocker})`);
            }
            console.log(`${icon} ${ring.name.padEnd(14)} ${label}`);
        }
        if (status.rings.length > 5) {
            console.log(chalk.dim(`  ⋯  ${status.rings.length - 5} more rings locked`));
        }
        // Show gates for current ring
        const currentRing = status.rings.find(r => r.status === 'InReview');
        if (currentRing) {
            console.log();
            console.log(`${currentRing.name} Gates:`);
            for (const gate of currentRing.gates) {
                const icon = gate.status === 'Completed' ? chalk.green('  ✅')
                    : gate.status === 'Pending' ? chalk.yellow('  ⏳')
                        : chalk.dim('  ⬜');
                const statusText = gate.status === 'Pending' ? 'Pending review'
                    : gate.status === 'Completed' ? ''
                        : gate.message || 'Not started';
                const info = gate.url ? chalk.dim(gate.url) : chalk.dim(statusText);
                console.log(`${icon} ${gate.name.padEnd(20)} ${info}`);
            }
        }
    }
}
/** Convert a NextAction to a CLI command string */
export function nextActionToCommand(action, id) {
    switch (action.type) {
        case 'ConfigureStep':
            switch (action.target) {
                case 'BasicInfo': return `devx app configure basic-info ${id}`;
                case 'TeamAndService': return `devx app configure team-service ${id}`;
                case 'RuntimeModel': return `devx app configure runtime ${id}`;
                case 'CodeRepo': return `devx app configure repo ${id}`;
                default: return `devx app configure ${action.target} ${id}`;
            }
        case 'UploadDocument':
            return `devx app upload-doc ${id} --file <path>`;
        case 'CompleteGate':
            return `devx app gate submit ${id}${action.ring ? ` --ring ${action.ring}` : ''} --gate ${action.target} --url <url>`;
        case 'SubmitPerfScale':
            return `devx app gate perf-scale ${id}${action.ring ? ` --ring ${action.ring}` : ''} --estimated-rps <n> --estimated-storage-gb <n>`;
        case 'PublishRing':
            return `devx app publish ${id}${action.ring ? ` --ring ${action.ring}` : ''}`;
        default:
            return `devx app ${action.type} ${id}`;
    }
}
//# sourceMappingURL=formatter.js.map