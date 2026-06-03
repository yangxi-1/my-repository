import type { GateName, RingName } from './types.js';

export const B2_RING_GATES: Record<string, GateName[]> = {
  SDFV2: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'NetworkReview'],
  MSIT: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'PerfScale', 'NetworkReview'],
  WW: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  GCCModerate: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  GCCHigh: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  DOD: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  Gallatin: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  BleuSC11: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  DelosSC12: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  AG08: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
  AG09: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
};

export const AUTO_CARRY_GATES: GateName[] = ['DesignReview', 'NetworkReview'];

export const PER_RING_GATES: GateName[] = ['SecurityReview', 'PrivacyReview', 'ComplianceReview'];

export const TRUST_GATE_HINTS: Record<string, string> = {
  SecurityReview: 'Link to TARA security assessment (e.g. https://aka.ms/tara)',
  PrivacyReview: 'Link to CELA privacy assessment (e.g. https://aka.ms/privacy)',
  ComplianceReview: 'Link to compliance review document',
};

export const B2_RING_ORDER: RingName[] = [
  'SDFV2', 'MSIT', 'WW',
  'GCCModerate', 'GCCHigh', 'DOD',
  'Gallatin', 'BleuSC11', 'DelosSC12',
  'AG08', 'AG09',
];
