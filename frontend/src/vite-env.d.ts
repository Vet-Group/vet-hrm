/// <reference types="vite/client" />

interface Window {
  /** CSRF token Frappe renders into the page; frappe-js-sdk sends it as X-Frappe-CSRF-Token. */
  csrf_token?: string
}
