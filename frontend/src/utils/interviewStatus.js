/** Statuses that mean the candidate can resume an unfinished interview. */
export function isResumableInterviewStatus(status) {
  return status === 'STARTED' || status === 'ACTIVE' || status === 'in_progress';
}

export function countInProgressInterviewsInSet(questionSet) {
  const interviews = Array.isArray(questionSet?.interviews) ? questionSet.interviews : [];
  return interviews.filter((interview) => isResumableInterviewStatus(interview?.status)).length;
}

export function countInProgressInterviewsInPairing(pairing) {
  const sets = Array.isArray(pairing?.questionSets) ? pairing.questionSets : [];
  return sets.reduce((sum, qs) => sum + countInProgressInterviewsInSet(qs), 0);
}

export function inProgressTooltip(count) {
  if (!count) return '';
  if (count === 1) {
    return 'Interview in progress — open this card to resume';
  }
  return `${count} unfinished interviews — open this card to resume`;
}
