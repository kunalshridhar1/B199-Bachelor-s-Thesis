export const maxQuestions = 30
export const difficultyLabels = { foundational: 'Foundational', intermediate: 'Intermediate', advanced: 'Advanced' }
const compare = (left, right) => left === right ? 0 : left < right ? -1 : 1

export function assessmentPlan(questions, count) {
  if (!Number.isInteger(count) || count < 1 || questions.length < count) return []
  const groups = new Map()
  for (const question of questions) {
    const topic = question.topic?.trim() || 'General'
    const difficulty = question.difficulty || 'intermediate'
    const key = JSON.stringify([topic.toLowerCase(), difficulty])
    if (!groups.has(key)) groups.set(key, { topic, difficulty, questions: [] })
    groups.get(key).questions.push(question)
  }
  const plan = [...groups.values()].map(group => {
    const weighted = count * group.questions.length
    return { ...group, take: Math.floor(weighted / questions.length), remainder: weighted % questions.length }
  })
  // Assign the remaining seats to the largest fractional quotas. Break ties
  // independently of the model's question order and the student's identity.
  const priority = [...plan].sort((left, right) => right.remainder - left.remainder
    || compare(left.topic.toLowerCase(), right.topic.toLowerCase())
    || compare(left.difficulty, right.difficulty))
  const remaining = count - plan.reduce((sum, group) => sum + group.take, 0)
  for (const group of priority.slice(0, remaining)) group.take++
  return plan
}

