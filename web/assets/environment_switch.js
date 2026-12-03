(function () {
  "use strict";

  class EnvironmentSwitch {
    constructor(container, courseId) {
      this.container = container;
      this.courseId = courseId;
      this.environmentType = null;
      this.environmentTypes = [];
      this.session = null;
      this.warningShown = new Set();
      this.renewing = false;
      this.heartbeatTimer = null;
      this.pollTimer = null;
      this.tickTimer = null;
      this.heartbeatPending = false;
      this.render();
      this.refresh();
    }

    async refresh() {
      try {
        const data = await window.learningClient.requestJson(
          "/api/environment/status?course_id=" + encodeURIComponent(this.courseId) +
            (this.environmentType ? "&environment_type=" + encodeURIComponent(this.environmentType) : "")
        );
        if (!data.supported) {
          this.container.hidden = true;
          return;
        }
        this.container.hidden = false;
        this.environmentTypes = data.environments || [];
        if (!this.environmentType && data.session && data.session.environment_type) {
          this.environmentType = data.session.environment_type;
        }
        if (!this.environmentType && this.environmentTypes.length) {
          this.environmentType = this.environmentTypes[0];
        }
        const previousSessionId = this.session ? this.session.session_id : null;
        this.session = data.session;
        this.warningLevel = this.session && this.session.warning_level ? this.warningLevel || 0 : 0;
        if (previousSessionId !== (this.session ? this.session.session_id : null)) {
          this.resetTimers();
        }
        this.render();
        this.maybeWarn();
      } catch (error) {
        this.container.hidden = false;
        this.session = null;
        this.renderError(error);
      }
    }

    resetTimers() {
      this.stopHeartbeat();
      if (this.pollTimer) clearInterval(this.pollTimer);
      this.pollTimer = null;
      if (this.tickTimer) clearInterval(this.tickTimer);
      this.tickTimer = null;
    }

    stopHeartbeat() {
      this.heartbeatPending = false;
      if (this.heartbeatTimer) {
        clearInterval(this.heartbeatTimer);
        this.heartbeatTimer = null;
      }
    }

    scheduleHeartbeat() {
      if (!this.session || this.session.status !== "ONLINE") return;
      if (this.heartbeatTimer) return;
      const seconds = Math.max(5, this.session.heartbeat_seconds || 45);
      this.heartbeatTimer = setInterval(() => this.heartbeat(), seconds * 1000);
    }

    async heartbeat() {
      if (!this.session || this.session.status !== "ONLINE") return;
      if (this.heartbeatPending) return;
      this.heartbeatPending = true;
      try {
        await window.learningClient.postJson("/api/environment/heartbeat", {
          course_id: this.courseId,
          session_id: this.session.session_id,
        });
      } catch (error) {
        // Error transitorio: no declarar perdida inmediatamente, solo detener
        // el timer para evitar solicitudes en cascada. El polling de estado
        // seguira ejecutandose cada 5 segundos y reanudara el heartbeat si la
        // sesion vuelve a estar ONLINE.
        this.stopHeartbeat();
      } finally {
        this.heartbeatPending = false;
      }
    }

    maybeWarn() {
      if (!this.session || this.session.status !== "ONLINE") return;
      const level = this.session.warning_level || 0;
      if (level && !this.warningShown.has(this.session.session_id + ":" + level)) {
        this.warningShown.add(this.session.session_id + ":" + level);
        this.showWarning(level);
      }
    }

    showWarning(level) {
      this.warningLevel = level;
      this.render();
    }

    async renew() {
      if (this.renewing || !this.session) return;
      this.renewing = true;
      try {
        const data = await window.learningClient.postJson("/api/environment/renew", {
          course_id: this.courseId,
          session_id: this.session.session_id,
        });
        const renewed = data.result || data;
        this.session = renewed;
        this.warningShown.clear();
        this.warningLevel = 0;
        this.resetTimers();
        this.render();
        this.scheduleHeartbeat();
      } catch (error) {
        this.renderError(error);
      } finally {
        this.renewing = false;
      }
    }

    async start() {
      this.renderStarting();
      try {
        const data = await window.learningClient.postJson("/api/environment/start", {
          course_id: this.courseId,
          environment_type: this.environmentType || undefined,
        });
        this.session = data.result || data;
        this.warningShown.clear();
        this.warningLevel = 0;
        this.resetTimers();
        this.render();
        this.scheduleHeartbeat();
      } catch (error) {
        this.renderError(error);
      }
    }

    async stop() {
      if (!this.session) return;
      try {
        const data = await window.learningClient.postJson("/api/environment/stop", {
          course_id: this.courseId,
          session_id: this.session.session_id,
        });
        const stopped = data.result || data;
        this.session = stopped;
        this.resetTimers();
        this.render();
      } catch (error) {
        this.renderError(error);
      }
    }

    renderStarting() {
      this.container.hidden = false;
      this.container.innerHTML =
        '<div class="env-switch env-starting"><span class="env-dot"></span><span>Conectando...</span></div>';
    }

    renderError(error) {
      this.container.hidden = false;
      this.container.innerHTML =
        '<div class="env-switch env-error"><span class="env-dot"></span><span>Error</span>' +
        '<button type="button" class="env-retry">Reintentar</button></div>';
      this.container.querySelector(".env-retry").addEventListener("click", () => this.refresh());
    }

    render() {
      this.container.hidden = false;
      if (!this.session) {
        const choices = this.environmentTypes.length > 1
          ? '<select class="env-type">' + this.environmentTypes.map((type) =>
              '<option value="' + type + '"' + (type === this.environmentType ? " selected" : "") + ">" + type + "</option>"
            ).join("") + "</select>"
          : "";
        this.container.innerHTML =
          '<div class="env-switch env-offline"><span class="env-dot"></span><span>Offline</span>' +
          choices +
          '<button type="button" class="env-start">Iniciar servidor</button></div>';
        const select = this.container.querySelector(".env-type");
        if (select) select.addEventListener("change", () => {
          this.environmentType = select.value;
        });
        this.container.querySelector(".env-start").addEventListener("click", () => this.start());
        return;
      }
      const state = this.session.status || "OFFLINE";
      const label = state === "ONLINE" ? "ONLINE" : state;
      const remaining = this.format(this.session.seconds_remaining || 0);
      const disconnect =
        state === "ONLINE"
          ? '<button type="button" class="env-stop">Desconectar</button>'
          : "";
      const warning = this.warningLevel
        ? '<div class="env-warning">Tu entorno se desconectará pronto. Tiempo restante: ' + remaining + ' ' +
          '<button type="button" class="env-renew">Mantener conectado el servidor</button></div>'
        : "";
      this.container.innerHTML =
        '<div class="env-switch env-' + state.toLowerCase() + '">' +
        '<span class="env-dot"></span><span>' + label + "</span>" +
        (state === "ONLINE" ? '<span class="env-remaining">Tiempo restante: ' + remaining + "</span>" : "") +
        disconnect +
        "</div>" + warning;
      const stop = this.container.querySelector(".env-stop");
      if (stop) stop.addEventListener("click", () => this.stop());
      const renew = this.container.querySelector(".env-renew");
      if (renew) renew.addEventListener("click", () => this.renew());
      if (this.pollTimer) clearInterval(this.pollTimer);
      this.pollTimer = setInterval(() => this.refresh(), 5000);
      if (this.tickTimer) clearInterval(this.tickTimer);
      this.tickTimer = setInterval(() => {
        if (!this.session || this.session.status !== "ONLINE") return;
        this.session.seconds_remaining = Math.max(0, this.session.seconds_remaining - 1);
        this.maybeWarn();
        this.render();
      }, 1000);
    }

    format(total) {
      const hours = Math.floor(total / 3600);
      const minutes = Math.floor((total % 3600) / 60);
      const seconds = total % 60;
      return [hours, minutes, seconds].map((value) => String(value).padStart(2, "0")).join(":");
    }
  }

  window.EnvironmentSwitch = EnvironmentSwitch;
})();
