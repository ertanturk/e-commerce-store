"use strict";

document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;

    const opener = event.target.closest("[data-dialog-open]");
    if (opener) {
        const dialog = document.getElementById(opener.dataset.dialogOpen);
        if (dialog instanceof HTMLDialogElement) dialog.showModal();
        return;
    }

    const closer = event.target.closest("[data-dialog-close]");
    if (closer) closer.closest("dialog")?.close();
});
