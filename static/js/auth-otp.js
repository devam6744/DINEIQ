document.addEventListener("DOMContentLoaded", () => {
  // Restore submit button state if page is loaded from browser back/forward cache
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    document.querySelectorAll("form[data-loading-form] button[type='submit']:not([data-no-disable])").forEach((btn) => {
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
      const orig = btn.getAttribute("data-original-label");
      if (orig) btn.textContent = orig;
    });
  });

  // Prevent accidental double submit while showing progress
  document.querySelectorAll("form[data-loading-form]").forEach((form) => {
    form.addEventListener("submit", () => {
      const btn = form.querySelector('button[type="submit"]:not([data-no-disable])');
      if (btn) {
        if (!btn.getAttribute("data-original-label")) {
          btn.setAttribute("data-original-label", btn.textContent.trim());
        }
        btn.disabled = true;
        btn.setAttribute("aria-busy", "true");
        const loadingText = btn.getAttribute("data-loading-label");
        if (loadingText) {
          btn.textContent = loadingText;
        }
      }
    });
  });

  // Live 30s resend OTP countdown
  const resendBtn = document.querySelector("[data-resend-btn]");
  if (resendBtn) {
    let remaining = parseInt(resendBtn.getAttribute("data-cooldown") || "0", 10);
    const labelBase = resendBtn.getAttribute("data-label") || "Resend OTP";

    const tick = () => {
      if (remaining > 0) {
        resendBtn.disabled = true;
        resendBtn.textContent = `${labelBase} (${remaining}s)`;
        remaining -= 1;
        window.setTimeout(tick, 1000);
      } else {
        resendBtn.disabled = false;
        resendBtn.textContent = labelBase;
      }
    };
    tick();
  }

  // Accessible password show/hide toggle for staff login
  document.querySelectorAll("[data-password-toggle]").forEach((toggleBtn) => {
    toggleBtn.addEventListener("click", () => {
      const targetId = toggleBtn.getAttribute("data-password-toggle");
      const input = document.getElementById(targetId);
      if (!input) return;
      const isHidden = input.type === "password";
      input.type = isHidden ? "text" : "password";
      toggleBtn.setAttribute("aria-pressed", String(isHidden));
      toggleBtn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
    });
  });
});
