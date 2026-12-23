import { apiRequest } from './client';

export type Role = 'fan' | 'admin';

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
}

export interface AuthResponse {
  token: string;
  user: User;
}

export interface SignupInput {
  email: string;
  password: string;
  name: string;
}

export interface LoginInput {
  email: string;
  password: string;
}

export const signup = (input: SignupInput) =>
  apiRequest<AuthResponse>('/api/auth/signup', { method: 'POST', body: input });

export const login = (input: LoginInput) =>
  apiRequest<AuthResponse>('/api/auth/login', { method: 'POST', body: input });

export const fetchMe = (token: string, signal?: AbortSignal) =>
  apiRequest<{ user: User }>('/api/auth/me', { token, signal });
