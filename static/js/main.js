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

  // Amazon/Flipkart style product media gallery switching + counter + zoom
  const thumbs = document.querySelectorAll("#pdp-thumbs .thumb-btn");
  const mainImg = document.getElementById("pdp-main-img");
  const mainVid = document.getElementById("pdp-main-video");
  const counterLabel = document.getElementById("pdp-counter-label");
  const totalMedia = thumbs.length || 1;
  if (thumbs.length && mainImg && mainVid) {
    thumbs.forEach((btn) => {
      btn.addEventListener("click", () => {
        const type = btn.getAttribute("data-media-type");
        const src = btn.getAttribute("data-media-src");
        const idx = btn.getAttribute("data-media-idx") || "1";
        thumbs.forEach((t) => t.classList.remove("active"));
        btn.classList.add("active");
        if (counterLabel) {
          counterLabel.textContent = `View ${idx} of ${totalMedia}`;
        }

        if (type === "video") {
          mainImg.classList.add("hidden");
          mainImg.classList.remove("is-zoomed");
          mainVid.classList.remove("hidden");
          if (mainVid.getAttribute("src") !== src) {
            mainVid.setAttribute("src", src);
          }
          mainVid.play().catch(() => {});
        } else {
          mainVid.pause();
          mainVid.classList.add("hidden");
          mainImg.classList.remove("hidden");
          mainImg.classList.add("is-switching");
          mainImg.setAttribute("src", src);
          setTimeout(() => mainImg.classList.remove("is-switching"), 240);
        }
      });
    });
  }

  // PDP Zoom toggle & Share pill
  const pdpZoomBtn = document.getElementById("pdp-zoom-btn");
  if (pdpZoomBtn && mainImg) {
    pdpZoomBtn.addEventListener("click", () => {
      const zoomed = mainImg.classList.toggle("is-zoomed");
      pdpZoomBtn.classList.toggle("active", zoomed);
    });
  }

  const shareBtn = document.getElementById("pdp-share-btn");
  if (shareBtn) {
    shareBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(window.location.href);
        const old = shareBtn.textContent;
        shareBtn.textContent = "COPIED!";
        setTimeout(() => {
          shareBtn.textContent = old;
        }, 1600);
      } catch {
        // Fallback no-op
      }
    });
  }

  // PDP Quantity Stepper (- / +)
  const qtyInp = document.getElementById("pdp-qty");
  document.querySelectorAll(".stepper-btn[data-step]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!qtyInp) return;
      const step = parseInt(btn.getAttribute("data-step") || "0", 10);
      const min = parseInt(qtyInp.getAttribute("min") || "1", 10);
      const max = parseInt(qtyInp.getAttribute("max") || "999", 10);
      const current = parseInt(qtyInp.value || "1", 10) || min;
      const next = Math.max(min, Math.min(max, current + step));
      qtyInp.value = String(next);
    });
  });

  // Smooth cursor-tracking 3D card tilt (desktop pointer devices only, zero mobile overhead)
  if (window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    const tiltTargets = document.querySelectorAll(".mm-card, .brand-showcase-card, .mm-viewall-card");
    tiltTargets.forEach((card) => {
      let rafId = null;
      let targetTransform = "";
      const applyTilt = () => {
        card.style.transform = targetTransform;
        rafId = null;
      };
      card.addEventListener("mousemove", (e) => {
        const rect = card.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const nx = (e.clientX - rect.left) / rect.width - 0.5;
        const ny = (e.clientY - rect.top) / rect.height - 0.5;
        const rotY = (nx * 9).toFixed(2);
        const rotX = (-ny * 9).toFixed(2);
        card.classList.add("is-tilting");
        targetTransform = `perspective(900px) rotateX(${rotX}deg) rotateY(${rotY}deg) scale3d(1.015, 1.015, 1)`;
        if (!rafId) rafId = requestAnimationFrame(applyTilt);
      });
      card.addEventListener("mouseleave", () => {
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = null;
        }
        card.classList.remove("is-tilting");
        card.style.transform = "";
      });
    });
  }

  // Hero showcase banner crossfade (pauses when tab is backgrounded)
  const heroSlides = document.querySelectorAll("#hero-showcase .mm-hero-slide");
  if (heroSlides.length > 1) {
    let slideIdx = 0;
    setInterval(() => {
      if (document.hidden) return;
      heroSlides[slideIdx].classList.remove("is-active");
      slideIdx = (slideIdx + 1) % heroSlides.length;
      heroSlides[slideIdx].classList.add("is-active");
    }, 4500);
  }

  // Smooth horizontal carousel arrow buttons
  document.querySelectorAll(".mm-carousel-outer").forEach((wrap) => {
    const scroller = wrap.querySelector(".mm-carousel-scroller");
    if (!scroller) return;
    wrap.querySelectorAll(".mm-nav-arrow[data-scroll-dir]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dir = parseInt(btn.getAttribute("data-scroll-dir") || "1", 10);
        const step = Math.max(280, Math.round(scroller.clientWidth * 0.78));
        scroller.scrollBy({ left: dir * step, behavior: "smooth" });
      });
    });
  });

  // Scale bottom-sheet / modal selector (Image 3 reference UI)
  document.querySelectorAll("[data-open-sheet]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-open-sheet");
      const sheet = document.getElementById(id);
      if (sheet) sheet.classList.remove("hidden");
    });
  });

  document.querySelectorAll("[data-close-sheet]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-close-sheet");
      const sheet = document.getElementById(id);
      if (sheet) sheet.classList.add("hidden");
    });
  });

  document.querySelectorAll(".sheet-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) backdrop.classList.add("hidden");
    });
  });

  document.querySelectorAll("input[name='scale'][data-scale-target]").forEach((radio) => {
    radio.addEventListener("change", () => {
      const lbl = document.getElementById(radio.getAttribute("data-scale-target"));
      const customWrap = document.getElementById(radio.getAttribute("data-custom-scale"));
      if (lbl) lbl.textContent = radio.value;
      if (customWrap) {
        const isOther = radio.value === "Other";
        customWrap.classList.toggle("hidden", !isOther);
        const inp = customWrap.querySelector("input");
        if (inp) inp.required = isOther;
      }
      const parentSheet = radio.closest(".sheet-backdrop");
      if (parentSheet && radio.value !== "Other") {
        parentSheet.classList.add("hidden");
      }
    });
  });

  // Live unit profit preview when adding a car
  const sellInp = document.querySelector(".input-profit-sell");
  const costInp = document.querySelector(".input-profit-cost");
  const profitPreview = document.getElementById("add-profit-preview");
  if (sellInp && costInp && profitPreview) {
    const updateProfitPreview = () => {
      const sell = parseFloat(sellInp.value);
      const cost = parseFloat(costInp.value || "0");
      if (!Number.isNaN(sell)) {
        const profit = sell - (Number.isNaN(cost) ? 0 : cost);
        profitPreview.textContent = `Profit per car: ₹${profit.toFixed(2)} (Sell ₹${sell.toFixed(2)} − Cost ₹${(Number.isNaN(cost) ? 0 : cost).toFixed(2)})`;
      } else {
        profitPreview.textContent = "Enter selling & cost price to preview unit profit.";
      }
    };
    sellInp.addEventListener("input", updateProfitPreview);
    costInp.addEventListener("input", updateProfitPreview);
  }

  // Bulk Drop: + Add Car, Remove Car, Custom Category/Scale, & Live Counter
  const bulkContainer = document.getElementById("bulk-cars-container");
  const bulkAddBtn = document.getElementById("bulk-add-car-btn");
  const bulkCountLbl = document.getElementById("bulk-count-label");
  if (bulkContainer && bulkAddBtn) {
    const syncBulkCards = () => {
      const cards = bulkContainer.querySelectorAll(".bulk-car-item");
      cards.forEach((card, idx) => {
        card.setAttribute("data-bulk-idx", String(idx));
        const title = card.querySelector(".bulk-car-title");
        if (title) title.textContent = `Car #${idx + 1}`;
        const removeBtn = card.querySelector(".bulk-remove-btn");
        if (removeBtn) removeBtn.classList.toggle("hidden", cards.length === 1);
        const photoInp = card.querySelector(".bulk-photo-input");
        if (photoInp) photoInp.setAttribute("name", `bulk_images_${idx}`);
      });
      if (bulkCountLbl) {
        bulkCountLbl.textContent = `${cards.length} car${cards.length === 1 ? "" : "s"} ready to push live`;
      }
    };

    bulkContainer.addEventListener("change", (e) => {
      const target = e.target;
      if (!(target instanceof HTMLElement)) return;
      const card = target.closest(".bulk-car-item");
      if (!card) return;
      if (target.classList.contains("bulk-cat-select")) {
        const customCat = card.querySelector(".bulk-custom-cat");
        if (customCat) {
          const isCust = target.value === "__custom__";
          customCat.classList.toggle("hidden", !isCust);
          customCat.required = isCust;
        }
      }
      if (target.classList.contains("bulk-scale-select")) {
        const customScale = card.querySelector(".bulk-custom-scale");
        if (customScale) {
          const isOther = target.value === "Other";
          customScale.classList.toggle("hidden", !isOther);
          customScale.required = isOther;
        }
      }
    });

    bulkContainer.addEventListener("click", (e) => {
      const btn = e.target instanceof HTMLElement ? e.target.closest(".bulk-remove-btn") : null;
      if (!btn) return;
      const card = btn.closest(".bulk-car-item");
      if (card && bulkContainer.querySelectorAll(".bulk-car-item").length > 1) {
        card.remove();
        syncBulkCards();
      }
    });

    bulkAddBtn.addEventListener("click", () => {
      const first = bulkContainer.querySelector(".bulk-car-item");
      if (!first) return;
      const clone = first.cloneNode(true);
      clone.querySelectorAll("input").forEach((inp) => {
        if (inp.type === "file") {
          inp.value = "";
        } else if (inp.name === "bulk_quantity") {
          inp.value = "1";
        } else if (inp.name === "bulk_year") {
          inp.value = "2025";
        } else if (inp.name === "bulk_series") {
          inp.value = "Mainline";
        } else if (inp.name === "bulk_color") {
          inp.value = "Flame Red";
        } else {
          inp.value = "";
        }
      });
      clone.querySelectorAll(".bulk-custom-cat, .bulk-custom-scale").forEach((el) => {
        el.classList.add("hidden");
        el.required = false;
      });
      bulkContainer.appendChild(clone);
      syncBulkCards();
    });

    syncBulkCards();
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

  // In-page Single Drop / Bulk Drop mode switcher on Add Car page
  const singlePanel = document.getElementById("single-drop-panel");
  const bulkPanel = document.getElementById("bulk-drop-panel");
  document.querySelectorAll("[data-drop-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-drop-mode");
      if (!singlePanel || !bulkPanel) return;
      const isBulk = mode === "bulk";
      singlePanel.classList.toggle("hidden", isBulk);
      bulkPanel.classList.toggle("hidden", !isBulk);
      document.querySelectorAll("[data-drop-mode]").forEach((b) => {
        b.classList.toggle("active", b.getAttribute("data-drop-mode") === mode);
      });
      if (window.history && window.history.replaceState) {
        const url = new URL(window.location.href);
        url.searchParams.set("mode", mode);
        window.history.replaceState({}, "", url.toString());
      }
    });
  });

  // Quick Edit modal handler
  const qeModal = document.getElementById("quick-edit-modal");
  const qeForm = document.getElementById("quick-edit-form");
  if (qeModal && qeForm) {
    const qeSub = document.getElementById("qe-car-subtitle");
    const qePrice = document.getElementById("qe-price");
    const qeCost = document.getElementById("qe-cost-price");
    const qeQty = document.getElementById("qe-quantity");
    const qeEta = document.getElementById("qe-eta");
    const qePo = document.getElementById("qe-po-deadline");

    document.querySelectorAll("[data-quick-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        qeForm.action = btn.getAttribute("data-url") || "";
        if (qeSub) qeSub.textContent = btn.getAttribute("data-name") || "";
        if (qePrice) qePrice.value = btn.getAttribute("data-price") || "";
        if (qeCost) qeCost.value = btn.getAttribute("data-cost-price") || "";
        if (qeQty) qeQty.value = btn.getAttribute("data-quantity") || "0";
        if (qeEta) qeEta.value = btn.getAttribute("data-eta") || "";
        if (qePo) qePo.value = btn.getAttribute("data-po-deadline") || "";
        qeModal.classList.remove("hidden");
      });
    });

    document.querySelectorAll("[data-close-quick-edit]").forEach((btn) => {
      btn.addEventListener("click", () => qeModal.classList.add("hidden"));
    });
    qeModal.addEventListener("click", (e) => {
      if (e.target === qeModal) qeModal.classList.add("hidden");
    });
  }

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
