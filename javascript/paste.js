// The server cannot see the clipboard. Paste reads an image here and hands it to the upload input.
function mossyPasteError(text) {
    const root = gradioApp().querySelector("#mossy_error");
    const area = root && root.querySelector("textarea");
    if (!area) return;
    area.value = text;
    updateInput(area);
    root.hidden = false;
    root.style.display = "";
}

async function mossyPasteImage() {
    const input = gradioApp().querySelector("#mossy_image input[type=file]");
    if (!input || !navigator.clipboard || !navigator.clipboard.read) {
        mossyPasteError("Clipboard paste is not available");
        return;
    }
    let items;
    try {
        items = await navigator.clipboard.read();
    } catch (error) {
        mossyPasteError("Clipboard paste was blocked");
        return;
    }
    for (const item of items) {
        const type = item.types.find((name) => name.startsWith("image/"));
        if (!type) continue;
        const blob = await item.getType(type);
        const file = new File([blob], "clipboard." + type.slice("image/".length), { type });
        const transfer = new DataTransfer();
        transfer.items.add(file);
        input.files = transfer.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
        return;
    }
    mossyPasteError("Clipboard has no image");
}

onAfterUiUpdate(() => {
    const root = gradioApp().querySelector("#mossy_paste");
    const button = root && (root.matches("button") ? root : root.querySelector("button"));
    if (!button || button.dataset.mossyBound) return;
    button.dataset.mossyBound = "1";
    button.addEventListener("click", (event) => {
        event.preventDefault();
        mossyPasteImage();
    });
});
