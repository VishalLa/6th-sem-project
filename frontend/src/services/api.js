import axios from 'axios'

const API = axios.create({ baseURL: import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000', timeout: 180_000 })

API.interceptors.request.use(cfg => {
  const token = localStorage.getItem('token')
  if (token) cfg.headers.Authorization = `Bearer ${token}`
  return cfg
})

API.interceptors.response.use(res => res, async err => {
  const status = err.response?.status
  if (status === 401) {
    localStorage.removeItem('token')
    try {
      const { useAuthStore } = await import('@/stores/auth')
      useAuthStore().logout()
    } catch (_) { /* app may still be starting */ }
    if (!window.location.hash.includes('/auth')) window.location.hash = '#/auth'
  }
  return Promise.reject(err)
})

const pause = ms => new Promise(resolve => setTimeout(resolve, ms))

async function pollJob(taskId, jobToken, { report = false, interval = 1200, timeout = 600_000 } = {}) {
  const started = Date.now()
  while (Date.now() - started < timeout) {
    const path = report ? `/reports/tasks/${taskId}` : `/chatbot/query/${taskId}`
    const response = await API.get(path, { params: { job_token: jobToken } })
    if (response.data.status === 'completed') return response.data
    if (response.data.status === 'failed') throw new Error(response.data.error || 'Background task failed')
    await pause(interval)
  }
  throw new Error('The request is still processing. Check the task again shortly.')
}

export const loginUser = (email, password) => {
  const fd = new URLSearchParams({ username: email, password })
  return API.post('/auth/login', fd, { headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })
}
export const registerUser = payload => API.post('/auth/register', {
  ...payload,
  email: payload.email || payload.email_id,
})
export const logoutUser = () => API.post('/auth/logout')
export const getMyProfile = () => API.get('/users/me')

export const uploadFiles = files => {
  const fd = new FormData()
  for (const file of files) fd.append('file', file)
  return API.post('/upload/detect', fd)
}

export const uploadFullPipeline = (file, opts = {}) => {
  const fd = new FormData()
  fd.append('file', file)
  return API.post('/upload/full-pipeline', fd, {
    params: { cycle_length: opts.cycleLength ?? 8 },
  })
}

export async function waitForDetection(sessionId, { interval = 1500, timeout = 600_000 } = {}) {
  const started = Date.now()
  while (Date.now() - started < timeout) {
    const response = await API.get('/my-reports')
    const session = response.data.sessions?.find(item => item.session_id === sessionId)
    if (session?.status === 'completed') return session
    if (session?.status === 'failed') throw new Error('Detection failed for this upload')
    await pause(interval)
  }
  throw new Error('Detection is still processing. Check the reports page shortly.')
}

export const getMyTransactions = (limit = 200, offset = 0) => API.get('/my-transactions', { params: { limit, offset } })
export const getMyFraudRings = (limit = 100, offset = 0) => API.get('/my-fraud-rings', { params: { limit, offset } })
export const fetchFileList = () => API.get('/my-reports')

async function getGeneratedReport(sessionId, format) {
  const suffix = format === 'csv' ? '/summary.csv' : '/report'
  const queued = await API.get(`/download/${encodeURIComponent(sessionId)}${suffix}`)
  const finished = await pollJob(queued.data.task_id, queued.data.job_token, { report: true })
  return finished.report
}

export async function downloadFile(sessionId) {
  const report = await getGeneratedReport(sessionId, 'json')
  return { data: new Blob([report.content], { type: report.media_type }), filename: report.filename }
}
export async function downloadCSV(sessionId) {
  const report = await getGeneratedReport(sessionId, 'csv')
  return { data: new Blob([report.content], { type: report.media_type }), filename: report.filename }
}

export const deleteReport = sessionId => API.delete(`/reports/${encodeURIComponent(sessionId)}`)
export const chatbotHealth = () => API.get('/health')
export async function chatbotQuery(query, sessionId = null, topK = null) {
  const queued = await API.post('/chatbot/query', { query, session_id: sessionId || null, top_k: topK })
  const finished = await pollJob(queued.data.task_id, queued.data.job_token)
  return { data: finished.result }
}
export const chatbotDatasetInfo = () => API.get('/chatbot/dataset/info')
export const chatbotSession = sessionId => API.get(`/chatbot/session/${encodeURIComponent(sessionId)}`)
export const chatbotResetSession = sessionId => API.post(`/chatbot/session/${encodeURIComponent(sessionId)}/reset`)
export const getVectorIndexStats = () => API.get('/chatbot/vector-index/stats')
export const deleteVectorIndex = () => API.delete('/chatbot/vector-index')
export const clearChatbotCache = () => API.delete('/chatbot/cache')
export const buildVectorDB = sessionId => API.post('/chatbot/vector-db/build', { session_id: sessionId })

export default API
