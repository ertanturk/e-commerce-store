"use strict";

document.addEventListener("DOMContentLoaded", () => {
    const menuButton = document.querySelector(".menu-toggle");
    const navigation = document.querySelector(".primary-navigation");
    if (menuButton && navigation) {
        menuButton.addEventListener("click", () => {
            const expanded =
                menuButton.getAttribute("aria-expanded") === "true";
            menuButton.setAttribute("aria-expanded", String(!expanded));
            menuButton.setAttribute(
                "aria-label",
                expanded ? "Menüyü aç" : "Menüyü kapat",
            );
            navigation.classList.toggle("is-open", !expanded);
        });
        navigation.addEventListener("keydown", (event) => {
            if (event.key === "Escape") {
                menuButton.setAttribute("aria-expanded", "false");
                menuButton.setAttribute("aria-label", "Menüyü aç");
                navigation.classList.remove("is-open");
                menuButton.focus();
            }
        });
    }

    document.querySelectorAll("[data-gallery]").forEach((gallery) => {
        const mainImage = gallery.querySelector("[data-gallery-main]");
        gallery.querySelectorAll("[data-gallery-image]").forEach((button) => {
            button.addEventListener("click", () => {
                if (!mainImage) return;
                mainImage.src = button.dataset.galleryImage;
                mainImage.alt = button.dataset.galleryAlt || "";
                gallery
                    .querySelectorAll("[data-gallery-image]")
                    .forEach((item) => {
                        item.classList.remove("is-active");
                        item.setAttribute("aria-pressed", "false");
                    });
                button.classList.add("is-active");
                button.setAttribute("aria-pressed", "true");
            });
        });
    });

    const billingType = document.querySelector("[data-billing-type]");
    if (billingType) {
        const billingGroups = document.querySelectorAll(
            "[data-billing-fields]",
        );
        const updateBillingFields = () => {
            billingGroups.forEach((group) => {
                const isActive =
                    group.dataset.billingFields === billingType.value;
                group.hidden = !isActive;
                group
                    .querySelectorAll("input, select, textarea")
                    .forEach((field) => {
                        field.disabled = !isActive;
                    });
            });
        };
        billingType.addEventListener("change", updateBillingFields);
        updateBillingFields();
    }

    const variantSelect = document.querySelector("[data-variant-select]");
    const productPrice = document.querySelector("[data-product-price]");
    const productStock = document.querySelector("[data-product-stock]");
    const setProductStockState = (state) => {
        if (!productStock) return;
        const states = {
            pending: [
                "•",
                "Seçenek seçin",
                "Stok bilgisi seçenek seçiminize göre güncellenir.",
            ],
            in: ["✓", "Stokta", "Bu seçenek şu anda satın alınabilir."],
            out: ["!", "Tükendi", "Bu seçenek şu anda stokta değil."],
        };
        const [icon, label, detail] = states[state];
        productStock.classList.remove("stock-in", "stock-out", "stock-pending");
        productStock.classList.add(`stock-${state}`);
        productStock.querySelector("[data-stock-icon]").textContent = icon;
        productStock.querySelector("[data-stock-label]").textContent = label;
        productStock.querySelector("[data-stock-detail]").textContent = detail;
    };
    if (variantSelect) {
        variantSelect.addEventListener("change", () => {
            const option = variantSelect.selectedOptions[0];
            if (!option?.value) {
                setProductStockState("pending");
                return;
            }

            const price = Number(option.dataset.price);
            if (productPrice && Number.isFinite(price)) {
                const formattedPrice = new Intl.NumberFormat("tr-TR", {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2,
                }).format(price);
                if (productPrice.firstChild) {
                    productPrice.firstChild.textContent = `${formattedPrice} `;
                }
            }

            const stock = Number(option.dataset.stock);
            if (Number.isFinite(stock)) {
                setProductStockState(stock > 0 ? "in" : "out");
            }
        });
    }

    const paymentMethods = document.querySelectorAll("[data-payment-method]");
    const installmentField = document.querySelector(
        "[data-payment-installments]",
    );
    const installmentSelect = installmentField?.querySelector("select");
    const updatePaymentOptions = () => {
        if (!installmentField || !installmentSelect) return;
        const selectedMethod = document.querySelector(
            "[data-payment-method]:checked",
        )?.value;
        const supportsInstallments = selectedMethod === "Credit Card";
        installmentField.hidden = !supportsInstallments;
        installmentSelect.disabled = !supportsInstallments;
        if (!supportsInstallments) installmentSelect.value = "1";
    };
    paymentMethods.forEach((method) => {
        method.addEventListener("change", updatePaymentOptions);
    });
    updatePaymentOptions();

    const cartToast = document.querySelector("[data-cart-toast]");
    if (cartToast) {
        const dismissCartToast = () => {
            if (cartToast.hidden) return;
            cartToast.classList.add("is-dismissing");
            window.setTimeout(() => {
                cartToast.hidden = true;
            }, 250);
        };
        cartToast
            .querySelector("[data-toast-dismiss]")
            ?.addEventListener("click", dismissCartToast);
        window.setTimeout(dismissCartToast, 4500);
    }

    const banner = document.querySelector("#cookie-banner");
    const dialog = document.querySelector("#cookie-dialog");
    const consentVersion = 2;
    const consentKey = `store-cookie-choice-v${consentVersion}`;
    const saveChoice = (choice) => {
        try {
            localStorage.setItem(
                consentKey,
                JSON.stringify({
                    version: consentVersion,
                    choice,
                    updated_at: new Date().toISOString(),
                    optional: false,
                }),
            );
            document
                .querySelectorAll("[data-cookie-save-status]")
                .forEach((status) => {
                    status.hidden = true;
                    status.textContent = "";
                });
            if (banner) banner.hidden = true;
            if (dialog?.open) dialog.close();
        } catch (_error) {
            document
                .querySelectorAll("[data-cookie-save-status]")
                .forEach((status) => {
                    status.textContent =
                        "Tercihiniz bu tarayıcıda kaydedilemedi. İzleme etkinleştirilmedi.";
                    status.hidden = false;
                });
            if (banner) banner.hidden = false;
        }
    };
    let hasChoice = false;
    try {
        const savedChoice = localStorage.getItem(consentKey);
        if (savedChoice) {
            const parsedChoice = JSON.parse(savedChoice);
            hasChoice =
                parsedChoice?.version === consentVersion &&
                ["all", "necessary"].includes(parsedChoice.choice);
        }
    } catch (_error) {
        hasChoice = false;
    }
    if (banner) banner.hidden = hasChoice;
    document.querySelectorAll("[data-cookie-choice]").forEach((button) => {
        button.addEventListener("click", () =>
            saveChoice(button.dataset.cookieChoice),
        );
    });
    document.querySelectorAll("[data-cookie-settings]").forEach((button) => {
        button.addEventListener("click", () => dialog?.showModal());
    });
    document
        .querySelector("[data-cookie-save]")
        ?.addEventListener("click", () => saveChoice("necessary"));

    if (
        window.location.pathname === "/information/cookies" &&
        dialog &&
        hasChoice
    ) {
        dialog.showModal();
    }
});
