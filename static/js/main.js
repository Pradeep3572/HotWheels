document.addEventListener("DOMContentLoaded", () => {
  // Login page tabs
  const tabButtons = document.querySelectorAll(".tab-btn[data-tab]");
  const panels = document.querySelectorAll(".auth-panel[data-panel]");
  if (tabButtons.length && panels.length) {
    tabButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-tab");
        tabButtons.forEach((b) => b.classList.toggle("active", b === btn));
        panels.forEach((p) =>
          p.classList.toggle("active", p.getAttribute("data-panel") === target)
        );
      });
    });
  }

  // Copy Admin UPI ID on checkout
  const copyBtn = document.getElementById("copy-upi-btn");
  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const upi = copyBtn.getAttribute("data-upi") || "";
      try {
        await navigator.clipboard.writeText(upi);
        copyBtn.textContent = "Copied!";
        setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1800);
      } catch {
        copyBtn.textContent = upi;
      }
    });
  }

  // Custom category toggle in Admin Add Product form
  const catSelect = document.querySelector("[data-custom-toggle]");
  if (catSelect) {
    const targetId = catSelect.getAttribute("data-custom-toggle");
    const targetEl = document.getElementById(targetId);
    const customInput = targetEl ? targetEl.querySelector("input") : null;
    const syncCustomCat = () => {
      if (!targetEl) return;
      const isCustom = catSelect.value === "__custom__";
      targetEl.classList.toggle("hidden", !isCustom);
      if (customInput) customInput.required = isCustom;
    };
    catSelect.addEventListener("change", syncCustomCat);
    syncCustomCat();
  }

  // Pre-booking toggle in Admin Add Product form
  const prebookCheck = document.getElementById("is-prebook-checkbox");
  const prebookWrap = document.getElementById("prebook-advance-wrap");
  const advanceInput = document.getElementById("prebook_advance_amount");
  if (prebookCheck && prebookWrap) {
    const syncPrebook = () => {
      const active = prebookCheck.checked;
      prebookWrap.classList.toggle("hidden", !active);
      if (advanceInput) advanceInput.required = active;
    };
    prebookCheck.addEventListener("change", syncPrebook);
    syncPrebook();
  }

  // Amazon/Flipkart style product media gallery switching
  const thumbs = document.querySelectorAll("#pdp-thumbs .thumb-btn");
  const mainImg = document.getElementById("pdp-main-img");
  const mainVid = document.getElementById("pdp-main-video");
  if (thumbs.length && mainImg && mainVid) {
    thumbs.forEach((btn) => {
      btn.addEventListener("click", () => {
        const type = btn.getAttribute("data-media-type");
        const src = btn.getAttribute("data-media-src");
        thumbs.forEach((t) => t.classList.remove("active"));
        btn.classList.add("active");

        if (type === "video") {
          mainImg.classList.add("hidden");
          mainVid.classList.remove("hidden");
          if (mainVid.getAttribute("src") !== src) {
            mainVid.setAttribute("src", src);
          }
          mainVid.play().catch(() => {});
        } else {
          mainVid.pause();
          mainVid.classList.add("hidden");
          mainImg.classList.remove("hidden");
          mainImg.setAttribute("src", src);
        }
      });
    });
  }

  // Toggle Delhivery tracking & reason inputs on Admin Transactions status dropdown
  document.querySelectorAll(".status-action-form").forEach((form) => {
    const select = form.querySelector(".order-status-select");
    const trackInput = form.querySelector(".tracking-input");
    const reasonInput = form.querySelector(".reason-input");
    if (!select) return;
    const syncFields = () => {
      const val = select.value;
      if (trackInput) {
        trackInput.classList.toggle("hidden", val !== "Approved");
      }
      if (reasonInput) {
        const showReason = val === "Rejected" || val === "Cancelled" || val === "Hold";
        reasonInput.classList.toggle("hidden", !showReason);
      }
    };
    select.addEventListener("change", syncFields);
    syncFields();
  });

  // Prevent accidental double-click on checkout submit (backend also enforces idempotency)
  const checkoutForm = document.getElementById("checkout-form");
  const submitBtn = document.getElementById("submit-order-btn");
  if (checkoutForm && submitBtn) {
    checkoutForm.addEventListener("submit", () => {
      submitBtn.disabled = true;
      submitBtn.textContent = "Submitting Order...";
    });
  }
});
