import { registerGateSubmitCommand } from './submit.js';
import { registerGatePerfScaleCommand } from './perf-scale.js';
import { registerGateApproveCommand, registerGateRejectCommand } from './approve.js';
export function registerGateCommand(program, api) {
    const gate = program
        .command('gate')
        .description('Manage review gates');
    registerGateSubmitCommand(gate, api, program);
    registerGatePerfScaleCommand(gate, api, program);
    registerGateApproveCommand(gate, api, program);
    registerGateRejectCommand(gate, api, program);
}
//# sourceMappingURL=index.js.map