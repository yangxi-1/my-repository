import chalk from 'chalk';
import { addGlobalOptions, getGlobalOptions } from '../utils/globals.js';
import { promptAppName, promptModel, promptDescription, promptInput, promptSelectFromList, promptConfirm, promptServiceTreeSearch, } from '../ui/prompts.js';
import { renderStatus } from '../ui/formatter.js';
import { basename } from 'node:path';
/**
 * Wraps a wizard step with retry/skip logic.
 * On failure, asks the user to retry or skip to the next step.
 */
async function retryableStep(stepTitle, fn) {
    while (true) {
        console.log();
        console.log(chalk.cyan.bold(`━━ ${stepTitle} ━━━━━━━━━━━━━━━━━━━━━━━━━━`));
        try {
            await fn();
            console.log();
            return;
        }
        catch (err) {
            console.error(chalk.red(`\n⚠️  Failed: ${err.message || err}`));
            const choice = await promptSelectFromList('What would you like to do?', [
                { value: 'retry', name: '🔄 Retry this step' },
                { value: 'skip', name: '⏭️  Skip and continue to next step' },
            ]);
            if (choice === 'skip') {
                console.log(chalk.yellow('⏭️  Skipped\n'));
                return;
            }
            // retry: loop continues
        }
    }
}
function shortenId(id) {
    return id.length > 8 ? `${id.slice(0, 8)}...` : id;
}
async function promptRepoSelection(api) {
    let org;
    try {
        const orgs = await api.getAdoOrganizations();
        if (orgs.length > 0) {
            org = await promptSelectFromList('Select Azure DevOps org:', orgs.map(value => ({ value, name: value })));
        }
    }
    catch {
        // Fall back to manual input below.
    }
    if (!org)
        org = await promptInput('Azure DevOps org:');
    let project;
    try {
        const projects = await api.getAdoProjects(org);
        if (projects.length > 0) {
            project = await promptSelectFromList('Select ADO project:', projects.map(value => ({ value, name: value })));
        }
    }
    catch {
        // Fall back to manual input below.
    }
    if (!project)
        project = await promptInput('ADO project:');
    let repo;
    try {
        const repos = await api.getAdoRepositories(org, project);
        if (repos.length > 0) {
            repo = await promptSelectFromList('Select repository:', repos.map(value => ({ value, name: value })));
        }
    }
    catch {
        // Fall back to manual input below.
    }
    if (!repo)
        repo = await promptInput('Repository name:');
    if (!org || !project || !repo) {
        throw new Error('Missing required fields (org, project, repo)');
    }
    return { org, project, repo };
}
async function promptTeamServiceSelection(api) {
    let serviceTreeId;
    const query = await promptServiceTreeSearch();
    if (query) {
        try {
            const services = await api.searchServiceTree(query);
            if (services.length > 0) {
                serviceTreeId = await promptSelectFromList('Select ServiceTree service:', services.map(service => ({
                    value: service.id,
                    name: `${service.name} (${shortenId(service.id)})`,
                })));
            }
        }
        catch {
            // Fall back to manual input below.
        }
    }
    if (!serviceTreeId) {
        serviceTreeId = await promptInput('ServiceTree ID (GUID):');
    }
    let icmTeam;
    try {
        const teams = await api.searchIcmTeams(serviceTreeId);
        if (teams.length > 0) {
            icmTeam = await promptSelectFromList('Select ICM team:', teams.map(team => ({
                value: team.teamName,
                name: team.tenantName ? `${team.teamName} (${team.tenantName})` : team.teamName,
            })));
        }
    }
    catch {
        // Fall back to manual input below.
    }
    if (!icmTeam) {
        icmTeam = await promptInput('ICM team name:');
    }
    if (!serviceTreeId || !icmTeam) {
        throw new Error('Missing required fields (ServiceTree ID, ICM team)');
    }
    return { serviceTreeId, icmTeam };
}
export function registerWizardCommand(program, api) {
    const cmd = program
        .command('apponboard')
        .description('Interactive one-stop onboarding — walks through all setup steps');
    addGlobalOptions(cmd);
    cmd.action(async () => {
        const globalOpts = getGlobalOptions(program);
        console.log();
        console.log(chalk.yellow.bold('╔══════════════════════════════════════════╗'));
        console.log(chalk.yellow.bold('║   App Onboarding Wizard                 ║'));
        console.log(chalk.yellow.bold('║   Interactive one-stop setup             ║'));
        console.log(chalk.yellow.bold('╚══════════════════════════════════════════╝'));
        console.log();
        // ── Choose: New app or Resume existing ──
        const wizardMode = await promptSelectFromList('What would you like to do?', [
            { value: 'new', name: '🆕 Create a new application' },
            { value: 'resume', name: '🔄 Resume an existing application' },
        ]);
        let id; // Always the Metagraph Identifier (used for API calls)
        let resolvedAppId; // The App ID if available (for display)
        let appName;
        let model;
        if (wizardMode === 'resume') {
            // ── Resume: look up existing app by App ID ──
            const inputAppId = await promptInput('App ID:');
            if (!inputAppId) {
                console.error(chalk.red('No App ID provided.'));
                return;
            }
            let status;
            try {
                status = await api.getStatus(inputAppId);
            }
            catch (err) {
                console.error(chalk.red(`❌ Could not find application with App ID: ${inputAppId}`));
                console.error(chalk.dim(`   Make sure you are using the App ID (not the Metagraph Identifier).`));
                return;
            }
            id = status.entityId; // Resolved Metagraph Identifier for API calls
            resolvedAppId = inputAppId; // User entered an App ID
            appName = status.entityName || id;
            model = (status.model || 'B2');
            console.log();
            console.log(chalk.green(`✅ Found application: ${chalk.bold(appName)} (App ID: ${resolvedAppId})`));
            console.log(`   Phase: ${status.phase} | Model: ${model}`);
            console.log();
            renderStatus(status, 'text');
            // Determine where to resume
            if (status.phase === 'Completed') {
                console.log(chalk.green.bold('\n🎉 This application is already fully onboarded!'));
                return;
            }
            if (!status.setup.isReady) {
                // Setup incomplete — show which steps are missing and offer to configure
                console.log(chalk.yellow('\n📋 Setup is not complete. Let\'s fix the missing steps.\n'));
                const missingSteps = status.setup.steps.filter(s => s.status !== 'Complete');
                for (const step of missingSteps) {
                    if (step.key === 'BasicInfo') {
                        await retryableStep('Configure Basic Info', async () => {
                            const desc = await promptInput('Description:');
                            if (!desc)
                                throw new Error('Description is required');
                            await api.configureBasicInfo(id, { description: desc });
                            console.log(chalk.green('✅ BasicInfo configured'));
                        });
                    }
                    else if (step.key === 'RuntimeModel') {
                        await retryableStep('Configure Runtime', async () => {
                            const runtimeModel = await promptModel();
                            await api.configureRuntime(id, { model: runtimeModel });
                            model = runtimeModel;
                            console.log(chalk.green(`✅ RuntimeModel configured: ${runtimeModel}`));
                        });
                    }
                    else if (step.key === 'CodeRepo') {
                        await retryableStep('Configure Code Repository', async () => {
                            const { org, project, repo } = await promptRepoSelection(api);
                            await api.configureRepo(id, { org, project, repo });
                            console.log(chalk.green(`✅ CodeRepo configured: ${org}/${project}/${repo}`));
                        });
                    }
                    else if (step.key === 'TeamAndService') {
                        await retryableStep('Configure Team & Service', async () => {
                            const { serviceTreeId, icmTeam } = await promptTeamServiceSelection(api);
                            await api.configureTeamService(id, { serviceTreeId, icmTeam });
                            console.log(chalk.green('✅ Team & Service configured'));
                        });
                    }
                    else if (step.key === 'Document') {
                        await retryableStep('Upload Design Document', async () => {
                            const rawPath = await promptInput('Design document file path (or Enter to skip):');
                            const filePath = rawPath?.trim().replace(/^["']|["']$/g, '') || '';
                            if (!filePath) {
                                console.log(chalk.yellow('⏭️  Skipped'));
                                return;
                            }
                            const docResult = await api.uploadDoc(id, { filePath, title: basename(filePath) });
                            console.log(chalk.green(`✅ Document uploaded: ${docResult.fileName}`));
                        });
                    }
                }
                // Re-check setup
                try {
                    status = await api.getStatus(id);
                }
                catch { /* ignore */ }
                if (!status.setup.isReady) {
                    console.log(chalk.yellow('\n⚠️  Setup still incomplete. Complete remaining steps and run wizard again.'));
                    renderStatus(status, 'text');
                    return;
                }
            }
            // Setup is ready — enter ring loop
            if (status.phase === 'Reviews' || status.phase === 'Publish' || status.phase === 'Setup') {
                await ringLoop(api, id, status, model, resolvedAppId);
            }
        }
        else {
            // ── New app flow (original) ──
            // ── Step 1: Create ────────────────────────────────
            console.log(chalk.cyan.bold('━━ Step 1/7: Create Application ━━━━━━━━━━━━━━━━━'));
            appName = await promptAppName();
            model = await promptModel();
            const description = await promptDescription();
            let result;
            try {
                result = await api.createApp({
                    name: appName,
                    model,
                    description,
                });
            }
            catch (err) {
                console.error(chalk.red(`\n❌ Create failed: ${err.message || err}`));
                return;
            }
            id = result.identifier;
            resolvedAppId = result.appId || undefined;
            const displayAppId = resolvedAppId ? `App ID: ${resolvedAppId}` : `Identifier: ${id}`;
            console.log(`\n${chalk.green('✅')} Application created: ${chalk.bold(appName)} (${displayAppId})`);
            console.log(`   Model: ${model} | Phase: Setup\n`);
            // ── Step 2: Basic Info ─────────────────────────────
            await retryableStep('Step 2/7: Configure Basic Info', async () => {
                console.log(chalk.dim(`   (description already set: "${description}")`));
                const updateDesc = await promptConfirm('Update description?');
                if (updateDesc) {
                    const newDesc = await promptInput('New description:') || description;
                    await api.configureBasicInfo(id, { description: newDesc });
                    console.log(chalk.green('✅ BasicInfo updated'));
                }
                else {
                    await api.configureBasicInfo(id, { description });
                    console.log(chalk.green('✅ BasicInfo configured'));
                }
            });
            // ── Step 3: Runtime ───────────────────────────────
            await retryableStep('Step 3/7: Configure Runtime', async () => {
                console.log(chalk.dim(`   Model already set to ${model} from creation.`));
                await api.configureRuntime(id, { model });
                console.log(chalk.green(`✅ RuntimeModel configured: ${model}`));
            });
            // ── Step 4: Virtual Account ───────────────────────
            await retryableStep('Step 4/7: Configure Virtual Account', async () => {
                if (model === 'B2') {
                    console.log(chalk.dim(`   B/B2 model — Virtual Account is auto-generated by backend (AP_SUBSTRATE\\{AppId}).`));
                    console.log(chalk.green('✅ Virtual Account auto-configured'));
                }
                else {
                    console.log(chalk.dim('   D model requires a Virtual Account name.'));
                    console.log(chalk.dim('   Format: AP_SUBSTRATE\\<account_name>'));
                    const vaName = await promptInput('Virtual Account Name (e.g. AP_SUBSTRATE\\MyApp):');
                    if (!vaName) {
                        throw new Error('Virtual Account Name is required for D model');
                    }
                    await api.configureVirtualAccount(id, { virtualAccountName: vaName });
                    console.log(chalk.green(`✅ Virtual Account configured: ${vaName}`));
                }
            });
            // ── Step 5: Code Repository ───────────────────────
            await retryableStep('Step 5/7: Configure Code Repository', async () => {
                const { org, project, repo } = await promptRepoSelection(api);
                await api.configureRepo(id, { org, project, repo });
                console.log(chalk.green(`✅ CodeRepo configured: ${org}/${project}/${repo}`));
            });
            // ── Step 6: Team & Service ────────────────────────
            await retryableStep('Step 6/7: Configure Team & Service', async () => {
                const { serviceTreeId, icmTeam } = await promptTeamServiceSelection(api);
                await api.configureTeamService(id, { serviceTreeId, icmTeam });
                console.log(chalk.green(`✅ Team & Service configured`));
            });
            // ── Step 7: Upload Document ───────────────────────
            await retryableStep('Step 7/7: Upload Design Document', async () => {
                const rawPath = await promptInput('Design document file path (or Enter to skip):');
                const filePath = rawPath?.trim().replace(/^["']|["']$/g, '') || '';
                if (!filePath) {
                    console.log(chalk.yellow('⏭️  Skipped'));
                    return; // skip is not an error
                }
                const docResult = await api.uploadDoc(id, { filePath, title: basename(filePath) });
                console.log(chalk.green(`✅ Document uploaded: ${docResult.fileName}`));
            });
            // ── Final Status ──────────────────────────────────
            console.log(chalk.cyan.bold('━━ Setup Status ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━'));
            let status;
            try {
                status = await api.getStatus(id);
                renderStatus(status, 'text');
            }
            catch (err) {
                console.error(chalk.red(`Could not fetch status: ${err.message}`));
            }
            // ── Ring Loop: Gate → Publish → Next Ring → ... → Complete ──
            if (status && status.setup.isReady) {
                await ringLoop(api, id, status, model, resolvedAppId);
            }
        } // end of new-app else block
        // ── Summary ───────────────────────────────────────
        console.log();
        console.log(chalk.green.bold('╔══════════════════════════════════════════╗'));
        console.log(chalk.green.bold('║   ✅ Wizard Complete!                    ║'));
        console.log(chalk.green.bold(`║   App: ${appName.padEnd(33)}║`));
        const bannerIdLabel = resolvedAppId ? `App ID: ${resolvedAppId}` : `ID: ${id.slice(0, 8)}`;
        console.log(chalk.green.bold(`║   ${bannerIdLabel.padEnd(38)}║`));
        console.log(chalk.green.bold('╚══════════════════════════════════════════╝'));
        console.log();
        const cmdId = resolvedAppId || id.slice(0, 8);
        console.log(chalk.dim('Useful commands:'));
        console.log(chalk.dim(`  devx status ${cmdId}           # Check status`));
        console.log(chalk.dim(`  devx watch ${cmdId}            # Watch for gate approvals`));
        console.log(chalk.dim(`  devx advance ${cmdId}          # Advance to next ring`));
        console.log();
    });
}
// ────────────────────────────────────────────────────────
// Ring Loop — walks through all rings: submit gates → publish → next
// ────────────────────────────────────────────────────────
/** Gates that auto-carry (no re-submission needed) */
const AUTO_CARRY_GATES = ['DesignReview', 'NetworkReview'];
/** Trust gates (per-ring ToDo) */
const TRUST_GATES = ['SecurityReview', 'PrivacyReview', 'ComplianceReview'];
const GATE_HINTS = {
    DesignReview: 'Tell the admin teams what changes you would like to make to your service',
    SecurityReview: 'Link to security assessment (e.g. TARA: https://aka.ms/tara)',
    PrivacyReview: 'Link to privacy/CELA assessment (e.g. https://aka.ms/privacy)',
    ComplianceReview: 'Link to compliance review document',
};
async function ringLoop(api, id, initialStatus, model, resolvedAppId) {
    let status = initialStatus;
    let ringIndex = 0;
    while (true) {
        // Refresh status
        try {
            status = await api.getStatus(id);
        }
        catch (err) {
            console.error(chalk.red(`Could not refresh status: ${err.message}`));
            return;
        }
        // Check if completed
        if (status.phase === 'Completed') {
            console.log();
            console.log(chalk.green.bold('🎉 All rings published! Onboarding is complete!'));
            return;
        }
        // Find current active ring
        const currentRing = status.rings.find(r => r.status === 'InReview' || r.status === 'ReviewComplete');
        if (!currentRing) {
            console.log(chalk.yellow('\nNo ring is currently actionable. Check status later.'));
            return;
        }
        ringIndex++;
        const totalRings = status.rings.length;
        const publishedCount = status.rings.filter(r => r.status === 'Published').length;
        console.log();
        console.log(chalk.cyan.bold(`━━ Ring ${ringIndex}: ${currentRing.name} (${publishedCount}/${totalRings} published) ━━━━━━━━━━━━━`));
        // ── Phase A: Submit gates if InReview ──
        if (currentRing.status === 'InReview') {
            const nonCompletedGates = currentRing.gates.filter(g => g.status !== 'Completed');
            if (nonCompletedGates.length > 0) {
                // Show auto-carry gates
                const autoCarried = currentRing.gates.filter(g => g.status === 'Completed' && AUTO_CARRY_GATES.includes(g.name));
                if (autoCarried.length > 0 && ringIndex > 1) {
                    console.log(chalk.green('   🔄 Auto-carried from previous ring:'));
                    for (const g of autoCarried) {
                        console.log(chalk.green(`      ✅ ${g.name}`));
                    }
                    console.log();
                }
                // Separate pending (already submitted) from not-started gates
                const pendingGates = nonCompletedGates.filter(g => g.status === 'Pending' || g.status === 'InProgress');
                const notStartedGates = nonCompletedGates.filter(g => g.status === 'NotStarted');
                if (pendingGates.length > 0) {
                    console.log(chalk.yellow(`   ${pendingGates.length} gate(s) already submitted, pending review:`));
                    for (const g of pendingGates) {
                        console.log(chalk.dim(`      ⏳ ${g.name} — ${g.status === 'Pending' ? 'Pending review' : g.status}`));
                    }
                    console.log();
                }
                if (notStartedGates.length > 0) {
                    console.log(chalk.yellow(`   ${notStartedGates.length} gate(s) not yet submitted:`));
                    for (const g of notStartedGates) {
                        console.log(chalk.dim(`      ⬜ ${g.name} — Not started`));
                    }
                    console.log();
                }
                // Build the list of gates to actually submit
                const gatesToSubmit = [];
                // Ask about pending gates — user can skip them
                for (const gate of pendingGates) {
                    const resubmit = await promptConfirm(`   ${gate.name} is pending review. Resubmit?`);
                    if (resubmit) {
                        gatesToSubmit.push(gate);
                    }
                    else {
                        console.log(chalk.dim(`      ⏭️  Skipping ${gate.name} (already pending)`));
                    }
                }
                // Not-started gates need submission
                if (notStartedGates.length > 0) {
                    const doSubmitNew = await promptConfirm(`Submit ${notStartedGates.length} new gate(s) for ${currentRing.name}?`);
                    if (doSubmitNew) {
                        gatesToSubmit.push(...notStartedGates);
                    }
                }
                if (gatesToSubmit.length === 0 && notStartedGates.length === 0 && pendingGates.length > 0) {
                    // All gates are pending, user skipped all — nothing to do
                    console.log(chalk.dim(`\n   All gates pending review. Resume later with:`));
                    console.log(chalk.dim(`     devx advance ${resolvedAppId || id.slice(0, 8)}`));
                    return;
                }
                if (gatesToSubmit.length === 0) {
                    console.log(chalk.dim(`\n   No gates to submit. Stopping wizard. Resume later with:`));
                    console.log(chalk.dim(`     devx advance ${resolvedAppId || id.slice(0, 8)}`));
                    return;
                }
                // Submit each gate with retry/skip
                for (const gate of gatesToSubmit) {
                    await retryableStep(`Gate: ${gate.name} → ${currentRing.name}`, async () => {
                        if (gate.name === 'NetworkReview') {
                            await submitNetworkGateInteractive(api, id, currentRing.name);
                        }
                        else if (gate.name === 'PerfScale') {
                            await submitPerfScaleInteractive(api, id, currentRing.name);
                        }
                        else if (gate.name === 'DesignReview') {
                            // DesignReview: description of changes
                            const hint = GATE_HINTS[gate.name];
                            console.log(chalk.dim(`      ${hint}`));
                            const desc = await promptInput(`   Description for ${gate.name}:`);
                            if (!desc) {
                                throw new Error(`No description provided for ${gate.name}`);
                            }
                            await api.submitGate(id, { ring: currentRing.name, gate: gate.name, description: desc });
                            console.log(chalk.green(`   ✅ ${gate.name} submitted`));
                        }
                        else {
                            // SecurityReview / PrivacyReview / ComplianceReview: assessment URL
                            const hint = GATE_HINTS[gate.name] || 'Assessment document URL';
                            console.log(chalk.dim(`      ${hint}`));
                            const url = await promptInput(`   Assessment URL for ${gate.name}:`);
                            if (!url) {
                                throw new Error(`No URL provided for ${gate.name}`);
                            }
                            await api.submitGate(id, { ring: currentRing.name, gate: gate.name, url });
                            console.log(chalk.green(`   ✅ ${gate.name} submitted`));
                        }
                    });
                }
                // Refresh status after submissions
                try {
                    status = await api.getStatus(id);
                }
                catch { /* ignore */ }
                // Re-check current ring
                const updatedRing = status.rings.find(r => r.name === currentRing.name);
                const stillPending = updatedRing?.gates.filter(g => g.status !== 'Completed') || [];
                if (stillPending.length > 0) {
                    console.log();
                    console.log(chalk.yellow(`   ⏳ ${stillPending.length} gate(s) still pending for ${currentRing.name}:`));
                    for (const g of stillPending) {
                        console.log(chalk.dim(`      - ${g.name}: ${g.status}`));
                    }
                    const waitForApproval = await promptConfirm('Wait for gate approvals? (will poll every 15s)');
                    if (waitForApproval) {
                        const approved = await pollForGateApproval(api, id, currentRing.name);
                        if (!approved) {
                            console.log(chalk.dim(`\n   Stopping wizard. Resume later with: devx advance ${resolvedAppId || id.slice(0, 8)}`));
                            return;
                        }
                    }
                    else {
                        console.log(chalk.dim(`\n   Stopping wizard. Resume later with: devx advance ${resolvedAppId || id.slice(0, 8)}`));
                        return;
                    }
                }
            }
        }
        // ── Phase B: Publish (ring should be ReviewComplete now) ──
        try {
            status = await api.getStatus(id);
        }
        catch { /* ignore */ }
        const ringToPublish = status.rings.find(r => r.name === currentRing.name);
        if (ringToPublish && (ringToPublish.status === 'ReviewComplete' || ringToPublish.gates.every(g => g.status === 'Completed'))) {
            console.log();
            console.log(chalk.bold(`   📦 All gates complete for ${currentRing.name}. Ready to publish!`));
            let published = false;
            while (!published) {
                const doPublish = await promptConfirm(`Publish ${currentRing.name}?`);
                if (!doPublish) {
                    console.log(chalk.dim(`\n   Stopping wizard. Publish later with: devx publish ${resolvedAppId || id.slice(0, 8)} --ring ${currentRing.name}`));
                    return;
                }
                try {
                    const pubResult = await api.publish(id, { ring: currentRing.name });
                    console.log(chalk.green(`   ✅ ${currentRing.name} published: ${pubResult.message}`));
                    published = true;
                }
                catch (err) {
                    console.error(chalk.red(`   ❌ Publish failed: ${err.message}`));
                    const choice = await promptSelectFromList('What would you like to do?', [
                        { value: 'retry', name: '🔄 Retry publish' },
                        { value: 'skip', name: '⏭️  Stop wizard (publish later manually)' },
                    ]);
                    if (choice === 'skip') {
                        console.log(chalk.dim(`   Resume later with: devx publish ${resolvedAppId || id.slice(0, 8)} --ring ${currentRing.name}`));
                        return;
                    }
                }
            }
        }
        else {
            console.log(chalk.yellow(`\n   ${currentRing.name} is not ready to publish yet.`));
            console.log(chalk.dim(`   Resume later with: devx advance ${resolvedAppId || id.slice(0, 8)}`));
            return;
        }
        // ── Phase C: Continue to next ring? ──
        const continueToNext = await promptConfirm('Continue to next ring?');
        if (!continueToNext) {
            console.log(chalk.dim(`\n   Resume later with: devx advance ${resolvedAppId || id.slice(0, 8)}`));
            return;
        }
    }
}
// ────────────────────────────────────────────────────────
// Gate submission helpers
// ────────────────────────────────────────────────────────
async function submitNetworkGateInteractive(api, id, ringName) {
    console.log(chalk.dim('      Network access review — declare outbound & inbound access needs'));
    console.log(chalk.dim('      Outbound: netsec@microsoft.com  |  Inbound: cafeddosteam@microsoft.com'));
    console.log();
    console.log(chalk.bold.yellow('      ┌─ Outbound Access'));
    const accessInternet = await promptConfirm('      My app needs to access Internet (outside Microsoft)?');
    const accessAzure = await promptConfirm('      My app needs to access Azure resources?');
    console.log();
    console.log(chalk.bold.yellow('      ┌─ Inbound Access'));
    console.log(chalk.dim('      │  Service Name (VirtualDirectory): name Cafe uses for request routing.'));
    console.log(chalk.dim('      │  Valid chars: a-z, A-Z, 0-9, dash (-), underscore (_)'));
    console.log(chalk.dim('      │  Leave blank if your job does not need inbound access (defaults to "/").'));
    const virtualDirInput = await promptInput('      Service name for routing (VirtualDirectory, optional):');
    const virtualDir = virtualDirInput || '/';
    if (virtualDir !== '/' && !/^[\w-]+$/.test(virtualDir)) {
        throw new Error('Invalid VirtualDirectory format. Only alphanumeric, dash, underscore allowed.');
    }
    let accessedFromExternal = false;
    if (virtualDir !== '/') {
        console.log(chalk.dim('      │  External = requests from outside Torus (AAD clients, plugins, Azure 3P)'));
        accessedFromExternal = await promptConfirm('      My app needs to be accessed from external networks?');
    }
    await api.submitGate(id, {
        ring: ringName,
        gate: 'NetworkReview',
        virtualDirectory: virtualDir,
        isAccessInternet: accessInternet,
        isAccessAzure: accessAzure,
        isAccessedFromExternal: accessedFromExternal,
    });
    console.log(chalk.green('      ✅ NetworkReview submitted'));
    if (accessInternet || accessAzure)
        console.log(chalk.dim('         📤 Outbound review → netsec@microsoft.com'));
    if (accessedFromExternal)
        console.log(chalk.dim('         📥 Inbound review  → cafeddosteam@microsoft.com'));
}
async function submitPerfScaleInteractive(api, id, ringName) {
    console.log(chalk.dim('      Performance & scale review — will be evaluated by Substrate Perf team'));
    const rps = await promptInput('      Estimated requests per second (RPS):');
    const storage = await promptInput('      Estimated storage (GB):');
    const rpsNum = parseInt(rps);
    const storageNum = parseInt(storage);
    if (isNaN(rpsNum) || isNaN(storageNum)) {
        throw new Error('Invalid numbers for RPS or storage');
    }
    await api.submitPerfScale(id, {
        ring: ringName,
        estimatedRps: rpsNum,
        estimatedStorageGb: storageNum,
    });
    console.log(chalk.green('      ✅ PerfScale submitted'));
}
async function pollForGateApproval(api, id, ringName) {
    const maxAttempts = 40; // 40 * 15s = 10 minutes
    for (let i = 0; i < maxAttempts; i++) {
        await new Promise(resolve => setTimeout(resolve, 15000));
        try {
            const status = await api.getStatus(id);
            const ring = status.rings.find(r => r.name === ringName);
            if (!ring)
                return false;
            const pending = ring.gates.filter(g => g.status !== 'Completed');
            const completed = ring.gates.filter(g => g.status === 'Completed').length;
            process.stdout.write(`\r   ⏳ Polling... ${completed}/${ring.gates.length} gates complete`);
            if (pending.length === 0) {
                console.log(chalk.green(`\n   ✅ All gates approved for ${ringName}!`));
                return true;
            }
        }
        catch {
            // Retry
        }
    }
    console.log(chalk.yellow(`\n   ⚠️  Timeout waiting for approvals.`));
    return false;
}
//# sourceMappingURL=wizard.js.map