import { api } from '@/api/client';

export const authApi = {
  checkSession: async (sessionId: string) => {
    return api.get(`/api/v1/auth/check?session_id=${sessionId}`);
  },

  login: async (data: { session_id: string; contact_info: string }) => {
    return api.post('/api/v1/auth/login', data);
  },

  register: async (data: { session_id: string; full_name: string; email: string; phone: string; role: string }) => {
    return api.post('/api/v1/auth/register', data);
  }
};