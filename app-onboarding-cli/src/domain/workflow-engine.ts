import type { WorkflowState, WorkflowStep, StepResult } from './workflow.js';
import { resolveInputs, rollbackOrder } from './workflow.js';

export interface StepExecutor {
  execute(step: WorkflowStep, inputs: Record<string, unknown>): Promise<Record<string, unknown>>;
  rollback?(step: WorkflowStep, result: StepResult): Promise<void>;
}

export interface WorkflowStore {
  save(state: WorkflowState): Promise<void>;
  load(id: string): Promise<WorkflowState | null>;
  list(): Promise<Array<{ id: string; name: string; status: string; updatedAt: string }>>;
  delete(id: string): Promise<void>;
}

export interface WorkflowEngineOptions {
  executors: Map<string, StepExecutor>;
  store: WorkflowStore;
  onStepStart?: (step: WorkflowStep) => void;
  onStepComplete?: (step: WorkflowStep, result: StepResult) => void;
  onStepFailed?: (step: WorkflowStep, error: Error) => void;
}

function cloneState(state: WorkflowState): WorkflowState {
  return JSON.parse(JSON.stringify(state)) as WorkflowState;
}

function getResult(state: WorkflowState, stepId: string): StepResult | undefined {
  return state.results.find((result) => result.stepId === stepId);
}

function setResult(state: WorkflowState, result: StepResult): void {
  const index = state.results.findIndex((entry) => entry.stepId === result.stepId);
  if (index >= 0) {
    state.results[index] = result;
    return;
  }

  state.results.push(result);
}

function createPendingResult(stepId: string, timestamp: string): StepResult {
  return {
    stepId,
    status: 'pending',
    startedAt: timestamp,
  };
}

function toError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error));
}

export class WorkflowEngine {
  constructor(private opts: WorkflowEngineOptions) {}

  /** Execute a workflow from the beginning or resume from last completed step */
  async run(state: WorkflowState): Promise<WorkflowState> {
    const workingState = cloneState(state);

    for (const step of workingState.steps) {
      const currentResult = getResult(workingState, step.id);
      if (currentResult?.status === 'completed' || currentResult?.status === 'skipped') {
        continue;
      }

      const executor = this.opts.executors.get(step.id);
      if (!executor) {
        const error = new Error(`No executor registered for step "${step.id}"`);
        const failedAt = new Date().toISOString();
        setResult(workingState, {
          ...(currentResult ?? createPendingResult(step.id, failedAt)),
          status: 'failed',
          error: error.message,
          completedAt: failedAt,
        });
        workingState.status = 'failed';
        workingState.updatedAt = failedAt;
        await this.opts.store.save(cloneState(workingState));
        this.opts.onStepFailed?.(step, error);
        return workingState;
      }

      const startedAt = new Date().toISOString();
      const runningResult: StepResult = {
        ...(currentResult ?? createPendingResult(step.id, startedAt)),
        status: 'running',
        error: undefined,
        output: undefined,
        startedAt,
        completedAt: undefined,
      };

      setResult(workingState, runningResult);
      workingState.status = 'running';
      workingState.updatedAt = startedAt;
      await this.opts.store.save(cloneState(workingState));
      this.opts.onStepStart?.(step);

      try {
        const output = await executor.execute(step, resolveInputs(step.inputs ?? {}, workingState.results));
        const completedAt = new Date().toISOString();
        const completedResult: StepResult = {
          ...runningResult,
          status: 'completed',
          output,
          completedAt,
        };

        setResult(workingState, completedResult);
        workingState.status = 'running';
        workingState.updatedAt = completedAt;
        await this.opts.store.save(cloneState(workingState));
        this.opts.onStepComplete?.(step, completedResult);
      } catch (error) {
        const normalizedError = toError(error);
        const failedAt = new Date().toISOString();
        const failedResult: StepResult = {
          ...runningResult,
          status: 'failed',
          error: normalizedError.message,
          completedAt: failedAt,
        };

        setResult(workingState, failedResult);
        workingState.status = 'failed';
        workingState.updatedAt = failedAt;
        await this.opts.store.save(cloneState(workingState));
        this.opts.onStepFailed?.(step, normalizedError);
        return workingState;
      }
    }

    const finishedAt = new Date().toISOString();
    workingState.status = 'completed';
    workingState.updatedAt = finishedAt;
    await this.opts.store.save(cloneState(workingState));
    return workingState;
  }

  /** Roll back completed steps in reverse order */
  async rollback(state: WorkflowState): Promise<WorkflowState> {
    const workingState = cloneState(state);

    for (const result of rollbackOrder(workingState)) {
      const step = workingState.steps.find((candidate) => candidate.id === result.stepId);
      if (!step) {
        continue;
      }

      const executor = this.opts.executors.get(step.id);
      if (step.rollbackable && executor?.rollback) {
        await executor.rollback(step, result);
      }

      const resetAt = new Date().toISOString();
      setResult(workingState, {
        stepId: result.stepId,
        status: 'pending',
        startedAt: resetAt,
      });
      workingState.updatedAt = resetAt;
      await this.opts.store.save(cloneState(workingState));
    }

    workingState.status = 'rolled-back';
    workingState.updatedAt = new Date().toISOString();
    await this.opts.store.save(cloneState(workingState));
    return workingState;
  }
}
