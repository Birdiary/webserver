// Returns a new validation object with one more vote for `entry`, mirroring
// what saveValidation() stores on the server, so the UI can show a freshly
// sent validation without waiting for the worker.
export function addValidationVote(validation, entry) {
  const latinName = entry && entry.latinName;
  if (!latinName) {
    return validation;
  }
  const previous = validation && typeof validation === 'object' ? validation : {};
  const summary = { ...(previous.summary || {}) };
  const existing = summary[latinName];
  summary[latinName] = {
    latinName,
    amount: ((existing && existing.amount) || 0) + 1,
  };
  return {
    ...previous,
    validations: [...(previous.validations || []), { ...entry }],
    summary,
  };
}
