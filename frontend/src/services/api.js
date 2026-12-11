import axios from 'axios';

const API_BASE_URL = process.env.REACT_APP_API_URL || 'https://ticket.algti.com';

// Create axios instance
export const authAPI = axios.create({
  baseURL: `${API_BASE_URL}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor to add token
authAPI.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

// Função para extrair mensagem de erro real
const getErrorMessage = (error) => {
  if (error.response?.data?.detail) {
    return error.response.data.detail;
  }
  if (error.response?.data?.message) {
    return error.response.data.message;
  }
  if (error.response?.data?.error) {
    return error.response.data.error;
  }
  if (typeof error.response?.data === 'string') {
    return error.response.data;
  }
  if (error.message) {
    return error.message;
  }
  return 'Erro desconhecido ao processar requisição';
};

// Response interceptor to handle token expiration
authAPI.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    
    // Adicionar mensagem de erro real ao erro
    error.userMessage = getErrorMessage(error);
    
    // Don't try to refresh if the request is already a refresh request
    if (originalRequest.url?.includes('/auth/refresh')) {
      localStorage.removeItem('token');
      delete authAPI.defaults.headers.common['Authorization'];
      window.location.href = '/login';
      return Promise.reject(error);
    }
    
    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true;
      
      try {
        const response = await authAPI.post('/auth/refresh');
        const { access_token } = response.data;
        
        localStorage.setItem('token', access_token);
        authAPI.defaults.headers.common['Authorization'] = `Bearer ${access_token}`;
        originalRequest.headers['Authorization'] = `Bearer ${access_token}`;
        
        return authAPI(originalRequest);
      } catch (refreshError) {
        localStorage.removeItem('token');
        delete authAPI.defaults.headers.common['Authorization'];
        window.location.href = '/login';
        return Promise.reject(refreshError);
      }
    }
    
    return Promise.reject(error);
  }
);

// Auth API
export const authService = {
  login: (username, password) => 
    authAPI.post('/auth/login', { username, password }),
  
  getCurrentUser: () => 
    authAPI.get('/auth/me'),
  
  refreshToken: () => 
    authAPI.post('/auth/refresh'),
};

// Tickets API
export const ticketsService = {
  getTickets: (params = {}) => {
    console.log('🔍 DEBUG API: Chamando /tickets/ com params:', params);
    return authAPI.get('/tickets/', { params });
  },
  
  getTicket: (id) => 
    authAPI.get(`/tickets/${id}`),
  
  createTicket: (data) => 
    authAPI.post('/tickets/', data),
  
  updateTicket: (id, data) => 
    authAPI.put(`/tickets/${id}`, data),
  
  addComment: (id, data) => 
    authAPI.post(`/tickets/${id}/comments`, data),
  
  uploadAttachment: (id, formData) => 
    authAPI.post(`/tickets/${id}/attachments`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' }
    }),
  
  deleteTicket: (id) =>
    authAPI.delete(`/tickets/${id}`),
  
  getTicketComments: (id) => 
    authAPI.get(`/tickets/${id}/comments`),
  
  getTechnicians: () => 
    authAPI.get('/users/technicians'),
};

// Users API
export const usersService = {
  getUsers: (params = {}) => 
    authAPI.get('/users/', { params }),
  
  getUser: (id) => 
    authAPI.get(`/users/${id}`),
  
  createUser: (data) => 
    authAPI.post('/users/', data),
  
  updateUser: (id, data) => 
    authAPI.put(`/users/${id}`, data),
  
  updateProfile: async (data) => {
    console.log('API: Sending updateProfile request with data:', data);
    console.log('API: Current token:', localStorage.getItem('token')?.substring(0, 20) + '...');
    console.log('API: Authorization header:', authAPI.defaults.headers.common['Authorization']?.substring(0, 30) + '...');
    try {
      const response = await authAPI.put('/users/profile', data);
      console.log('API: updateProfile response:', response);
      return response;
    } catch (error) {
      console.error('API: updateProfile error:', error);
      console.error('API: Error response data:', error.response?.data);
      console.error('API: Error response status:', error.response?.status);
      console.error('API: Error response headers:', error.response?.headers);
      throw error;
    }
  },
  
  changePassword: (data) => 
    authAPI.put('/users/profile/password', data),
  
  markTutorialViewed: () => 
    authAPI.put('/users/profile/tutorial-viewed'),
  
  deactivateUser: (id) => 
    authAPI.delete(`/users/${id}`),
  
  activateUser: (id) => 
    authAPI.put(`/users/${id}/activate`),
  
  deleteUser: (id) => 
    authAPI.delete(`/users/${id}/delete`),
  
  getTechnicians: () => 
    authAPI.get('/users/technicians'),
};

// Categories API
export const categoriesService = {
  getCategories: (params = {}) => 
    authAPI.get('/categories/', { params }),
  
  getCategory: (id) => 
    authAPI.get(`/categories/${id}`),
  
  createCategory: (data) => 
    authAPI.post('/categories/', data),
  
  updateCategory: (id, data) => 
    authAPI.put(`/categories/${id}`, data),
  
  deactivateCategory: (id) => 
    authAPI.delete(`/categories/${id}`),
  
  activateCategory: (id) => 
    authAPI.put(`/categories/${id}/activate`),
};

// Companies API
export const companiesService = {
  getCompanies: (params = {}) => 
    authAPI.get('/companies/', { params }),
  
  getCompany: (id) => 
    authAPI.get(`/companies/${id}`),
  
  createCompany: (data) => 
    authAPI.post('/companies/', data),
  
  updateCompany: (id, data) => 
    authAPI.put(`/companies/${id}`, data),
  
  deactivateCompany: (id) => 
    authAPI.delete(`/companies/${id}`),
  
  activateCompany: (id) => 
    authAPI.put(`/companies/${id}/activate`),
  
  getCompanyUsers: (id) => 
    authAPI.get(`/companies/${id}/users`),
  
  getFinancialReport: (companyId, year, month) => 
    authAPI.get(`/reports/financial/company/${companyId}`, { 
      params: { year, month } 
    }),
};

// Dashboard API
export const dashboardService = {
  getStats: (params = {}) => 
    authAPI.get('/dashboard/stats', { params }),
  
  getTicketsByMonth: (params = {}) => 
    authAPI.get('/dashboard/tickets-by-month', { params }),
  
  getTechnicianPerformance: (params = {}) => 
    authAPI.get('/dashboard/technician-performance', { params }),
  
  getPriorityTrends: (params = {}) => 
    authAPI.get('/dashboard/priority-trends', { params }),
};

// Settings API
export const settingsService = {
  getSettings: () => 
    authAPI.get('/settings'),
  updateSettings: (data) => 
    authAPI.put('/settings', data),
  saveSettings: (data) => 
    authAPI.put('/settings', data),
  resetSettings: () => 
    authAPI.post('/settings/reset'),
  testEmail: (data) => 
    authAPI.post('/settings/test-email', data)
};

// Ticket Templates API
export const templatesService = {
  getTemplates: (params) => authAPI.get('/templates/', { params }),
  getTemplate: (id) => authAPI.get(`/templates/${id}`),
  createTemplate: (data) => authAPI.post('/templates/', data),
  updateTemplate: (id, data) => authAPI.put(`/templates/${id}`, data),
  deleteTemplate: (id) => authAPI.delete(`/templates/${id}`)
};

// Knowledge Base API
export const knowledgeService = {
  getArticles: (params) => authAPI.get('/knowledge/articles', { params }),
  getArticle: (id) => authAPI.get(`/knowledge/articles/${id}`),
  createArticle: (data) => authAPI.post('/knowledge/articles', data),
  updateArticle: (id, data) => authAPI.put(`/knowledge/articles/${id}`, data),
  deleteArticle: (id) => authAPI.delete(`/knowledge/articles/${id}`),
  searchArticles: (query) => authAPI.get('/knowledge/search', { params: { q: query } }),
  getFAQ: () => authAPI.get('/knowledge/faq'),
  uploadAttachment: (id, file) => {
    const form = new FormData();
    form.append('file', file);
    return authAPI.post(`/knowledge/articles/${id}/attachments`, form, {
      headers: { 'Content-Type': 'multipart/form-data' }
    });
  },
  deleteAttachment: (id, attachmentId) =>
    authAPI.delete(`/knowledge/articles/${id}/attachments/${attachmentId}`),
  attachmentUrl: (id, attachmentId) =>
    `${authAPI.defaults.baseURL}/knowledge/articles/${id}/attachments/${attachmentId}/download?token=${localStorage.getItem('token')}`
};

// Assets API
export const assetsService = {
  // Asset Categories
  getCategories: () => authAPI.get('/assets/categories/'),
  createCategory: (data) => authAPI.post('/assets/categories/', data),
  updateCategory: (id, data) => authAPI.put(`/assets/categories/${id}`, data),
  deleteCategory: (id) => authAPI.delete(`/assets/categories/${id}`),
  
  // Assets
  getAssets: (params) => authAPI.get('/assets', { params }),
  getAsset: (id) => authAPI.get(`/assets/${id}`),
  createAsset: (data) => authAPI.post('/assets', data),
  updateAsset: (id, data) => authAPI.put(`/assets/${id}`, data),
  deleteAsset: (id) => authAPI.delete(`/assets/${id}`)
};

// Export individual APIs for easier imports
export const usersAPI = usersService;
// Chat API - REMOVIDO (funcionalidade eliminada)

// Evaluations API
const evaluationsService = {
  // Ticket evaluations
  createEvaluation: (ticketId, evaluationData) => 
    authAPI.post(`/evaluations/tickets/${ticketId}/evaluation`, evaluationData),
  getEvaluation: (ticketId) => 
    authAPI.get(`/evaluations/tickets/${ticketId}/evaluation`),
  updateEvaluation: (ticketId, evaluationData) => 
    authAPI.put(`/evaluations/tickets/${ticketId}/evaluation`, evaluationData),
  deleteEvaluation: (ticketId) => 
    authAPI.delete(`/evaluations/tickets/${ticketId}/evaluation`),
  
  // Evaluations list
  getEvaluations: (params = {}) => {
    const queryParams = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== null && value !== undefined && value !== '') {
        queryParams.append(key, value);
      }
    });
    return authAPI.get(`/evaluations/evaluations?${queryParams}`);
  },
  
  // Metrics
  getSatisfactionMetrics: (days = 30, technicianId = null) => {
    const params = new URLSearchParams({ days: days.toString() });
    if (technicianId) params.append('technician_id', technicianId);
    return authAPI.get(`/evaluations/metrics/satisfaction?${params}`);
  },
  getTechnicianMetrics: (days = 30) => 
    authAPI.get(`/evaluations/metrics/technicians?days=${days}`)
};

export const ticketsAPI = ticketsService;
export const categoriesAPI = categoriesService;
export const settingsAPI = settingsService;
// Reports API
const reportsService = {
  // Performance reports
  getTechnicianPerformance: (days = 30, technicianId = null, startDate = null, endDate = null) => {
    const params = new URLSearchParams();
    if (startDate && endDate) {
      params.append('start_date', startDate);
      params.append('end_date', endDate);
    } else {
      params.append('days', days.toString());
    }
    if (technicianId) params.append('technician_id', technicianId.toString());
    return authAPI.get(`/reports/performance/technicians?${params}`);
  },
  
  // Department metrics
  getDepartmentMetrics: (days = 30) => 
    authAPI.get(`/reports/metrics/department?days=${days}`),
  
  // Timeline metrics
  getTimelineMetrics: (days = 30, interval = 'daily') => 
    authAPI.get(`/reports/metrics/timeline?days=${days}&interval=${interval}`),
  
  // SLA analysis
  getSLAAnalysis: (days = 30) => 
    authAPI.get(`/reports/sla/analysis?days=${days}`),
  
  // Export data
  getExportData: (reportType, days = 30, format = 'json') => 
    authAPI.get(`/reports/export/data?report_type=${reportType}&days=${days}&format=${format}`),
  
  // Novos relatórios customizados com filtros de data
  getGeneralReport: (startDate, endDate) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return authAPI.get(`/reports/general?${params}`);
  },
  
  getReportByCompany: (startDate, endDate, companyId = null) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    if (companyId) params.append('company_id', companyId.toString());
    return authAPI.get(`/reports/by-company?${params}`);
  },
  
  getReportByUser: (startDate, endDate, userId = null) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    if (userId) params.append('user_id', userId.toString());
    return authAPI.get(`/reports/by-user?${params}`);
  },
  
  getReportByUserCompany: (startDate, endDate, companyId = null, userId = null) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    if (companyId) params.append('company_id', companyId.toString());
    if (userId) params.append('user_id', userId.toString());
    return authAPI.get(`/reports/by-user-company?${params}`);
  },
  
  getReportByCategory: (startDate, endDate, categoryId = null) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    if (categoryId) params.append('category_id', categoryId.toString());
    return authAPI.get(`/reports/by-category?${params}`);
  },
  
  getDetailedCompanyUserReport: (startDate, endDate, companyId = null, userId = null) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    if (companyId) params.append('company_id', companyId.toString());
    if (userId) params.append('user_id', userId.toString());
    return authAPI.get(`/reports/detailed-company-user?${params}`);
  },
  
  // Relatórios avançados adicionais
  getSatisfactionAnalysis: (startDate, endDate) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return authAPI.get(`/reports/advanced/satisfaction-analysis?${params}`);
  },
  
  getReopenedAnalysis: (startDate, endDate) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return authAPI.get(`/reports/advanced/reopened-analysis?${params}`);
  },
  
  getProductivityAnalysis: (startDate, endDate) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return authAPI.get(`/reports/advanced/productivity-analysis?${params}`);
  },
  
  getFinancialConsolidated: (startDate, endDate) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return authAPI.get(`/reports/advanced/financial-consolidated?${params}`);
  },
  
  getWorkloadDistribution: (startDate, endDate) => {
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return authAPI.get(`/reports/advanced/workload-distribution?${params}`);
  }
};

export const evaluationsAPI = evaluationsService;
export const reportsAPI = reportsService;
