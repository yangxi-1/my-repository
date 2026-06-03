export type StepStatus = 'pending' | 'running' | 'completed' | 'failed' | 'skipped';

export interface WorkflowStep {
  id: string;
  name: string;
  /** Human-readable description */
  description: string;
  /** Whether this step can be rolled back */
  rollbackable?: boolean;
  /** Input template references, e.g. '{{steps.register.output.id}}' */
  inputs?: Record<string, string>;
}

export interface StepResult {
  stepId: string;
  status: StepStatus;
  output?: Record<string, unknown>;
  error?: string;
  startedAt: string;
  completedAt?: string;
}

export interface WorkflowState {
  id: string;
  name: string;
  steps: WorkflowStep[];
  results: StepResult[];
  status: 'pending' | 'running' | 'completed' | 'failed' | 'rolled-back';
  createdAt: string;
  updatedAt: string;
}

function createPendingResult(stepId: string, timestamp: string): StepResult {
  return {
    stepId,
    status: 'pending',
    startedAt: timestamp,
  };
}

function resultFor(state: WorkflowState, stepId: string): StepResult | undefined {
  return state.results.find((result) => result.stepId === stepId);
}

function resolvePath(value: unknown, path: string | undefined): unknown {
  if (!path) {
    return value;
  }

  return path.split('.').reduce<unknown>((current, segment) => {
    if (current && typeof current === 'object' && segment in current) {
      return (current as Record<string, unknown>)[segment];
    }

    return undefined;
  }, value);
}

function stringifyResolved(value: unknown): string {
  if (typeof value === 'string') {
    return value;
  }

  if (value === undefined) {
    return '';
  }

  return JSON.stringify(value);
}

/** Create a fresh workflow state from step definitions */
export function createWorkflow(id: string, name: string, steps: WorkflowStep[]): WorkflowState {
  const now = new Date().toISOString();

  return {
    id,
    name,
    steps,
    results: steps.map((step) => createPendingResult(step.id, now)),
    status: 'pending',
    createdAt: now,
    updatedAt: now,
  };
}

/** Find the next pending step */
export function nextPendingStep(state: WorkflowState): WorkflowStep | null {
  for (const step of state.steps) {
    const result = resultFor(state, step.id);
    if (!result || result.status === 'pending') {
      return step;
    }
  }

  return null;
}

/** Check if the workflow can be resumed (has at least one completed step and isn't done) */
export function canResume(state: WorkflowState): boolean {
  const hasCompletedStep = state.results.some((result) => result.status === 'completed');
  return hasCompletedStep && state.status !== 'completed' && state.status !== 'rolled-back';
}

/** Get completed steps in reverse order (for rollback) */
export function rollbackOrder(state: WorkflowState): StepResult[] {
  return [...state.steps]
    .reverse()
    .map((step) => resultFor(state, step.id))
    .filter((result): result is StepResult => result?.status === 'completed');
}

/** Resolve template references like '{{steps.register.output.id}}' against step results */
export function resolveInputs(
  inputs: Record<string, string>,
  results: StepResult[],
): Record<string, unknown> {
  const templatePattern = /^\{\{steps\.([^.]+)\.output(?:\.(.+))?\}\}$/;
  const inlineTemplatePattern = /\{\{steps\.([^.]+)\.output(?:\.([^}]+))?\}\}/g;

  return Object.fromEntries(
    Object.entries(inputs).map(([key, value]) => {
      const exactMatch = value.match(templatePattern);
      if (exactMatch) {
        const [, stepId, outputPath] = exactMatch;
        const result = results.find((candidate) => candidate.stepId === stepId);
        return [key, resolvePath(result?.output, outputPath)];
      }

      const resolvedValue = value.replace(inlineTemplatePattern, (_, stepId: string, outputPath?: string) => {
        const result = results.find((candidate) => candidate.stepId === stepId);
        return stringifyResolved(resolvePath(result?.output, outputPath));
      });

      return [key, resolvedValue];
    }),
  );
}
