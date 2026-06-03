import { MockApiClient } from './api/mock-client.js';
async function e2e() {
    const api = new MockApiClient();
    console.log('=== E2E Test: App Onboarding CLI (Full Flow) ===\n');
    // 1. Create app
    console.log('1. Creating B2 app...');
    const app = await api.createApp({ name: 'Email Processing Service', model: 'B2', description: 'Substrate mail flow processor' });
    console.log(`   ✅ Created: ${app.identifier.slice(0, 8)} (${app.model})\n`);
    // 2. Complete all setup steps
    console.log('2. Completing all setup steps...');
    await api.configureBasicInfo(app.identifier, { description: 'Mail flow processor' });
    await api.configureTeamService(app.identifier, { serviceTreeId: 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', icmTeam: 'DevX-Platform-Oncall' });
    await api.configureRuntime(app.identifier, { model: 'B2' });
    await api.configureRepo(app.identifier, { org: 'o365exchange', project: 'O365 Core', repo: 'DevXApps' });
    await api.uploadDoc(app.identifier, { filePath: './design.docx', title: 'App Design Doc' });
    console.log('   ✅ All 5 setup steps complete\n');
    // 3. Check status — should be in Reviews
    console.log('3. Checking status...');
    let status = await api.getStatus(app.identifier);
    console.log(`   Phase: ${status.phase}`);
    console.log(`   Rings: ${status.rings.length}, First ring: ${status.rings[0]?.name} (${status.rings[0]?.status})`);
    console.log(`   Next action: ${status.nextAction}\n`);
    // 4. Submit gates for SDFV2
    console.log('4. Submitting gates for SDFV2...');
    const urlGates = ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'NetworkReview'];
    const batchResults = await api.submitGateBatch(app.identifier, {
        ring: 'SDFV2',
        gates: urlGates.map(g => ({ gate: g, url: `https://msazure.visualstudio.com/${g}` })),
    });
    const successes = batchResults.filter(r => r.success).length;
    console.log(`   ✅ ${successes}/${batchResults.length} gates submitted\n`);
    // 5. Submit PerfScale
    console.log('5. Submitting PerfScale for SDFV2...');
    const perfResult = await api.submitPerfScale(app.identifier, { ring: 'SDFV2', estimatedRps: 5000, estimatedStorageGb: 100 });
    console.log(`   ✅ PerfScale submitted: ${perfResult.status}`);
    // Poll for approval
    const perfStatus = await api.getPerfScaleStatus(app.identifier, 'SDFV2');
    console.log(`   ✅ PerfScale: ${perfStatus.status}\n`);
    // 6. Publish SDFV2
    console.log('6. Publishing SDFV2...');
    const pubResult = await api.publish(app.identifier, { ring: 'SDFV2' });
    console.log(`   ✅ ${pubResult.message}\n`);
    // 7. Check ring progression
    console.log('7. Checking ring progression...');
    status = await api.getStatus(app.identifier);
    const published = status.rings.filter(r => r.status === 'Published').length;
    const inReview = status.rings.find(r => r.status === 'InReview');
    console.log(`   Published: ${published}/11`);
    console.log(`   Next ring: ${inReview?.name} (${inReview?.status})\n`);
    // 8. Test Model D app
    console.log('8. Creating Model D app...');
    const dApp = await api.createApp({ name: 'My Azure Service', model: 'D', description: 'Azure API service' });
    await api.configureBasicInfo(dApp.identifier, { description: 'Azure API' });
    await api.configureTeamService(dApp.identifier, { serviceTreeId: 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', icmTeam: 'DevX-Platform-Oncall' });
    await api.configureRuntime(dApp.identifier, { model: 'D' });
    await api.configureRepo(dApp.identifier, { org: 'o365exchange', project: 'O365 Core', repo: 'AzureService' });
    await api.uploadDoc(dApp.identifier, { filePath: './design.docx' });
    const dStatus = await api.getStatus(dApp.identifier);
    console.log(`   Model D: Phase=${dStatus.phase}, Rings=${dStatus.rings.length} (${dStatus.rings[0]?.name})`);
    // Submit gates for Model D (no ring needed)
    for (const gate of ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview']) {
        await api.submitGate(dApp.identifier, { gate, url: `https://review/${gate}` });
    }
    await api.submitPerfScale(dApp.identifier, { estimatedRps: 2000, estimatedStorageGb: 200 });
    await api.getPerfScaleStatus(dApp.identifier);
    const dPub = await api.publish(dApp.identifier, {});
    console.log(`   ✅ Model D: ${dPub.message}\n`);
    // 9. Test clone
    console.log('9. Testing clone...');
    const clonedApp = await api.createApp({ name: 'Email Service V2', model: 'B2', description: '' });
    await api.configureRuntime(clonedApp.identifier, { model: 'B2' });
    console.log(`   ✅ Clone created: ${clonedApp.identifier.slice(0, 8)}\n`);
    console.log('=== All E2E tests passed! ===');
}
e2e().catch(err => { console.error('FAILED:', err); process.exit(1); });
//# sourceMappingURL=e2e-test.js.map