import { describe, it, expect, vi } from 'vitest';
import { outputResult, renderStatus } from '../ui/formatter.js';
// Capture console.log output
function captureLog(fn) {
    const logs = [];
    const spy = vi.spyOn(console, 'log').mockImplementation((...args) => {
        logs.push(args.map(String).join(' '));
    });
    fn();
    spy.mockRestore();
    return logs.join('\n');
}
describe('formatter', () => {
    describe('outputResult', () => {
        it('F-01: format=json outputs valid JSON', () => {
            const data = { id: '123', name: 'test' };
            const output = captureLog(() => outputResult(data, 'json', () => 'text'));
            expect(() => JSON.parse(output)).not.toThrow();
            expect(JSON.parse(output)).toEqual(data);
        });
        it('F-02: format=text calls custom renderer', () => {
            const renderer = vi.fn(() => 'custom text');
            captureLog(() => outputResult({}, 'text', renderer));
            expect(renderer).toHaveBeenCalled();
        });
    });
    describe('renderStatus', () => {
        const baseStatus = {
            entityType: 'app',
            entityId: '12345678-1234-1234-1234-123456789012',
            appId: 'a1b2c3d4-e5f6-7890-abcd-ef1234567890',
            entityName: 'TestApp',
            model: 'B2',
            phase: 'Setup',
            setup: {
                isReady: false,
                steps: [
                    { key: 'BasicInfo', status: 'Complete', missing: [] },
                    { key: 'TeamAndService', status: 'Incomplete', missing: ['ServiceTreeId', 'IcmTeam'] },
                    { key: 'RuntimeModel', status: 'Incomplete', missing: ['RuntimeModel'] },
                    { key: 'CodeRepo', status: 'Incomplete', missing: ['Org', 'Project', 'Repo'] },
                    { key: 'Document', status: 'Incomplete', missing: ['DesignDocument'] },
                ],
            },
            rings: [],
            currentRing: null,
            overallProgress: '1/5 setup steps complete',
            nextAction: { type: 'ConfigureStep', target: 'TeamAndService', description: 'Configure team and service tree' },
        };
        it('F-06: Setup phase shows progress and step list', () => {
            const output = captureLog(() => renderStatus(baseStatus, 'text'));
            expect(output).toContain('Setup Steps');
            expect(output).toContain('1/5');
            expect(output).toContain('BasicInfo');
        });
        it('F-07: Reviews phase B2 shows ring topology', () => {
            const reviewStatus = {
                ...baseStatus,
                phase: 'Reviews',
                setup: { isReady: true, steps: baseStatus.setup.steps.map(s => ({ ...s, status: 'Complete', missing: [] })) },
                rings: [
                    { name: 'SDFV2', status: 'InReview', gates: [{ name: 'DesignReview', status: 'NotStarted' }], publish: { taskName: 'GriffinServiceOnboarding_SDFV2', status: 'NotStarted' }, blockedBy: [] },
                    { name: 'MSIT', status: 'Locked', gates: [], publish: { taskName: 'GriffinServiceOnboarding_MSIT', status: 'NotStarted' }, blockedBy: [{ name: 'SDFV2', reason: 'Previous ring not published' }] },
                ],
                currentRing: 'SDFV2',
                overallProgress: '0/2 rings published',
            };
            const output = captureLog(() => renderStatus(reviewStatus, 'text'));
            expect(output).toContain('Ring Progression');
            expect(output).toContain('SDFV2');
        });
        it('F-08: Reviews phase Model D shows gate list', () => {
            const dStatus = {
                ...baseStatus,
                model: 'D',
                phase: 'Reviews',
                setup: { isReady: true, steps: baseStatus.setup.steps.map(s => ({ ...s, status: 'Complete', missing: [] })) },
                rings: [
                    {
                        name: 'Azure',
                        status: 'InReview',
                        gates: [
                            { name: 'DesignReview', status: 'NotStarted' },
                            { name: 'SecurityReview', status: 'Completed' },
                        ],
                        publish: { taskName: 'GriffinServiceOnboarding_Azure', status: 'NotStarted' },
                        blockedBy: [],
                    },
                ],
                currentRing: 'Azure',
                overallProgress: '0/1 rings published',
            };
            const output = captureLog(() => renderStatus(dStatus, 'text'));
            expect(output).toContain('Gates');
            expect(output).toContain('Model D');
        });
        it('F-09: format=json outputs complete status JSON', () => {
            const output = captureLog(() => renderStatus(baseStatus, 'json'));
            const parsed = JSON.parse(output);
            expect(parsed.entityId).toBe(baseStatus.entityId);
            expect(parsed.setup).toBeDefined();
            expect(parsed.setup.steps).toBeDefined();
        });
    });
});
//# sourceMappingURL=formatter.test.js.map