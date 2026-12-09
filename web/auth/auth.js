/**
 * Auth frontend module for academyLab
 * Handles registration, login, email verification, password reset
 */

"use strict";

const auth = (function () {
  const API_BASE = "/api/auth";

  async function requestJson(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });

    let payload;
    try {
      payload = await response.json();
    } catch (error) {
      throw new Error(`Respuesta inválida del servidor (HTTP ${response.status}).`);
    }

    if (!response.ok || payload.ok === false) {
      throw new Error(payload.error || `Error HTTP ${response.status}`);
    }

    return payload;
  }

  function postJson(path, payload) {
    return requestJson(path, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  function getJson(path) {
    return requestJson(path, { method: "GET" });
  }

  function showError(form, fieldName, message) {
    const field = form.querySelector(`[name="${fieldName}"]`);
    if (!field) return;

    const errorEl = field.parentElement.querySelector(".form-error");
    if (errorEl) {
      errorEl.textContent = message;
      errorEl.style.display = "block";
    }
    field.setAttribute("aria-invalid", "true");
  }

  function clearError(form, fieldName) {
    const field = form.querySelector(`[name="${fieldName}"]`);
    if (!field) return;

    const errorEl = field.parentElement.querySelector(".form-error");
    if (errorEl) {
      errorEl.textContent = "";
      errorEl.style.display = "none";
    }
    field.removeAttribute("aria-invalid");
  }

  function clearAllErrors(form) {
    form.querySelectorAll(".form-error").forEach((el) => {
      el.textContent = "";
      el.style.display = "none";
    });
    form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
  }

  function validatePassword(password) {
    const checks = {
      length: password.length >= 12,
      upper: /[A-Z]/.test(password),
      lower: /[a-z]/.test(password),
      digit: /[0-9]/.test(password),
      special: /[!@#$%^&*()_+\-=[\]{}|;:,.<>?]/.test(password),
    };
    return checks;
  }

  function updatePasswordRequirements(password) {
    const checks = validatePassword(password);
    document.querySelectorAll(".password-requirements .req").forEach((el) => {
      const req = el.dataset.req;
      if (checks[req]) {
        el.classList.add("met");
      } else {
        el.classList.remove("met");
      }
    });
  }

  function isPasswordValid(password) {
    const checks = validatePassword(password);
    return Object.values(checks).every(Boolean);
  }

  function togglePasswordVisibility(button) {
    const input = button.parentElement.querySelector("input");
    const isHidden = input.type === "password";
    input.type = isHidden ? "text" : "password";
    button.setAttribute("aria-pressed", isHidden);
    button.querySelector(".eye-open").style.display = isHidden ? "none" : "inline";
    button.querySelector(".eye-closed").style.display = isHidden ? "inline" : "none";
  }

  function setLoading(button, loading) {
    if (loading) {
      button.disabled = true;
      button.dataset.originalText = button.textContent;
      button.innerHTML = '<span class="spinner" aria-hidden="true"></span> Procesando...';
    } else {
      button.disabled = false;
      button.textContent = button.dataset.originalText || button.textContent;
    }
  }

  // Register form
  function initRegisterForm() {
    const form = document.getElementById("register-form");
    if (!form) return;

    const passwordInput = form.querySelector("#password");
    const confirmInput = form.querySelector("#confirm_password");

    // Password toggle
    form.querySelectorAll(".password-toggle").forEach((btn) => {
      btn.addEventListener("click", () => togglePasswordVisibility(btn));
    });

    // Password requirements live update
    passwordInput.addEventListener("input", () => {
      updatePasswordRequirements(passwordInput.value);
      clearError(form, "password");
    });

    confirmInput.addEventListener("input", () => {
      clearError(form, "confirm_password");
    });

    form.querySelectorAll("input").forEach((input) => {
      input.addEventListener("input", () => clearError(form, input.name));
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAllErrors(form);

      const fullName = form.full_name.value.trim();
      const email = form.email.value.trim().toLowerCase();
      const password = form.password.value;
      const confirmPassword = form.confirm_password.value;

      let hasErrors = false;

      if (!fullName) {
        showError(form, "full_name", "El nombre completo es obligatorio.");
        hasErrors = true;
      }

      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        showError(form, "email", "Formato de correo inválido.");
        hasErrors = true;
      }

      if (!isPasswordValid(password)) {
        showError(form, "password", "La contraseña no cumple los requisitos.");
        hasErrors = true;
      }

      if (password !== confirmPassword) {
        showError(form, "confirm_password", "Las contraseñas no coinciden.");
        hasErrors = true;
      }

      if (hasErrors) return;

      const submitBtn = form.querySelector('button[type="submit"]');
      setLoading(submitBtn, true);

      try {
        const result = await postJson(`${API_BASE}/register`, {
          full_name: fullName,
          email,
          password,
        });

        // Store dev token if present (for testing without email)
        if (result.result?.dev_verification_token) {
          localStorage.setItem("dev_verification_token", result.result.dev_verification_token);
        }

        // Redirect to verification page
        window.location.href = "/auth/verify";
      } catch (error) {
        showError(form, "email", error.message);
      } finally {
        setLoading(submitBtn, false);
      }
    });
  }

  // Login form
  function initLoginForm() {
    const form = document.getElementById("login-form");
    if (!form) return;

    // Password toggle
    form.querySelectorAll(".password-toggle").forEach((btn) => {
      btn.addEventListener("click", () => togglePasswordVisibility(btn));
    });

    form.querySelectorAll("input").forEach((input) => {
      input.addEventListener("input", () => clearError(form, input.name));
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAllErrors(form);

      const email = form.email.value.trim().toLowerCase();
      const password = form.password.value;

      let hasErrors = false;

      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        showError(form, "email", "Formato de correo inválido.");
        hasErrors = true;
      }

      if (!password) {
        showError(form, "password", "La contraseña es obligatoria.");
        hasErrors = true;
      }

      if (hasErrors) return;

      const submitBtn = form.querySelector('button[type="submit"]');
      setLoading(submitBtn, true);

      try {
        await postJson(`${API_BASE}/login`, { email, password });
        window.location.href = "/";
      } catch (error) {
        showError(form, "email", error.message);
      } finally {
        setLoading(submitBtn, false);
      }
    });
  }

  // Verify email page
  function initVerifyEmail() {
    const token = new URLSearchParams(window.location.search).get("token");
    const devToken = localStorage.getItem("dev_verification_token");

    const verifyState = document.getElementById("verify-state");
    const verifySuccess = document.getElementById("verify-success");
    const verifyError = document.getElementById("verify-error");
    const errorMessage = document.getElementById("verify-error-message");

    async function verify(tokenToUse) {
      verifyState.style.display = "block";
      verifySuccess.style.display = "none";
      verifyError.style.display = "none";

      try {
        await postJson(`${API_BASE}/verify-email`, { token: tokenToUse });
        verifyState.style.display = "none";
        verifySuccess.style.display = "block";
        localStorage.removeItem("dev_verification_token");
      } catch (error) {
        verifyState.style.display = "none";
        verifyError.style.display = "block";
        errorMessage.textContent = error.message;
      }
    }

    if (token) {
      verify(token);
    } else if (devToken) {
      verify(devToken);
    } else {
      verifyState.style.display = "none";
      verifyError.style.display = "block";
      errorMessage.textContent = "No se encontró token de verificación. Verifica el enlace en tu correo.";
    }
  }

  // Forgot password form
  function initForgotPasswordForm() {
    const form = document.getElementById("forgot-form");
    if (!form) return;

    const successDiv = document.getElementById("forgot-success");

    form.querySelector("input").addEventListener("input", () => clearError(form, "email"));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAllErrors(form);

      const email = form.email.value.trim().toLowerCase();

      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        showError(form, "email", "Formato de correo inválido.");
        return;
      }

      const submitBtn = form.querySelector('button[type="submit"]');
      setLoading(submitBtn, true);

      try {
        const result = await postJson(`${API_BASE}/forgot-password`, { email });

        form.style.display = "none";
        successDiv.style.display = "block";

        // Store dev token if present
        if (result.result?.dev_reset_token) {
          localStorage.setItem("dev_reset_token", result.result.dev_reset_token);
        }
      } catch (error) {
        // Generic message - don't reveal if email exists
        form.style.display = "none";
        successDiv.style.display = "block";
      } finally {
        setLoading(submitBtn, false);
      }
    });
  }

  // Reset password form
  function initResetPasswordForm() {
    const form = document.getElementById("reset-form");
    const loadingState = document.getElementById("reset-loading");
    const errorState = document.getElementById("reset-error");
    const successState = document.getElementById("reset-success");
    const errorMessage = document.getElementById("reset-error-message");

    const token = new URLSearchParams(window.location.search).get("token");
    const devToken = localStorage.getItem("dev_reset_token");

    const passwordInput = form.querySelector("#password");
    const confirmInput = form.querySelector("#confirm_password");

    // Password toggle
    form.querySelectorAll(".password-toggle").forEach((btn) => {
      btn.addEventListener("click", () => togglePasswordVisibility(btn));
    });

    // Password requirements live update
    passwordInput.addEventListener("input", () => {
      updatePasswordRequirements(passwordInput.value);
      clearError(form, "password");
    });

    confirmInput.addEventListener("input", () => {
      clearError(form, "confirm_password");
    });

    async function validateToken(tokenToUse) {
      try {
        // Just check if token is valid by trying to use it with a dummy password
        // The actual validation happens on submit
        loadingState.style.display = "none";
        form.style.display = "block";
        return true;
      } catch (error) {
        loadingState.style.display = "none";
        errorState.style.display = "block";
        errorMessage.textContent = error.message;
        return false;
      }
    }

    if (token) {
      validateToken(token);
    } else if (devToken) {
      validateToken(devToken);
    } else {
      loadingState.style.display = "none";
      errorState.style.display = "block";
      errorMessage.textContent = "No se encontró token de restablecimiento. Solicita un nuevo enlace.";
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAllErrors(form);

      const password = form.password.value;
      const confirmPassword = form.confirm_password.value;
      const tokenToUse = token || devToken;

      let hasErrors = false;

      if (!isPasswordValid(password)) {
        showError(form, "password", "La contraseña no cumple los requisitos.");
        hasErrors = true;
      }

      if (password !== confirmPassword) {
        showError(form, "confirm_password", "Las contraseñas no coinciden.");
        hasErrors = true;
      }

      if (hasErrors) return;

      const submitBtn = form.querySelector('button[type="submit"]');
      setLoading(submitBtn, true);

      try {
        await postJson(`${API_BASE}/reset-password`, {
          token: tokenToUse,
          new_password: password,
        });

        form.style.display = "none";
        successState.style.display = "block";
        localStorage.removeItem("dev_reset_token");
      } catch (error) {
        showError(form, "password", error.message);
      } finally {
        setLoading(submitBtn, false);
      }
    });
  }

  // Resend verification form
  function initResendVerificationForm() {
    const form = document.getElementById("resend-form");
    if (!form) return;

    const successDiv = document.getElementById("resend-success");

    form.querySelector("input").addEventListener("input", () => clearError(form, "email"));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAllErrors(form);

      const email = form.email.value.trim().toLowerCase();

      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        showError(form, "email", "Formato de correo inválido.");
        return;
      }

      const submitBtn = form.querySelector('button[type="submit"]');
      setLoading(submitBtn, true);

      try {
        await postJson(`${API_BASE}/resend-verification`, { email });
        form.style.display = "none";
        successDiv.style.display = "block";
      } catch (error) {
        // Generic message
        form.style.display = "none";
        successDiv.style.display = "block";
      } finally {
        setLoading(submitBtn, false);
      }
    });
  }

  // Social auth handlers
  function initSocialAuth() {
    const googleBtn = document.getElementById("google-login");
    const githubBtn = document.getElementById("github-login");

    if (googleBtn) {
      googleBtn.addEventListener("click", async () => {
        try {
          const result = await getJson(`${API_BASE}/google`);
          if (result.result?.url) {
            window.location.href = result.result.url;
          }
        } catch (error) {
          console.error("Google auth error:", error);
        }
      });
    }

    if (githubBtn) {
      githubBtn.addEventListener("click", async () => {
        try {
          const result = await getJson(`${API_BASE}/github`);
          if (result.result?.url) {
            window.location.href = result.result.url;
          }
        } catch (error) {
          console.error("GitHub auth error:", error);
        }
      });
    }
  }

  // Initialize social auth on page load
  if (document.getElementById("google-login") || document.getElementById("github-login")) {
    initSocialAuth();
  }
})();