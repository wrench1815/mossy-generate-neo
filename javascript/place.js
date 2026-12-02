// Below moves the box into the script stack. Off puts it back under the prompt.
function mossyPlace(below) {
    const root = gradioApp();
    const box = root.querySelector("#mossy_generate_neo");
    const scripts = root.querySelector("#txt2img_script_container");
    if (!box || !scripts) return;
    let home = root.querySelector("#mossy_home");
    if (!home) {
        home = document.createElement("div");
        home.id = "mossy_home";
        home.style.display = "none";
        box.parentNode.insertBefore(home, box);
    }
    if (below) {
        // First in the script stack: above ControlNet and the Script dropdown.
        if (box !== scripts.firstElementChild) scripts.insertBefore(box, scripts.firstElementChild);
    } else if (box.previousElementSibling !== home) {
        home.parentNode.insertBefore(box, home.nextSibling);
    }
}

onAfterUiUpdate(() => {
    const input = gradioApp().querySelector("#mossy_below input[type=checkbox]");
    if (!input) return;
    if (!input.dataset.mossyBound) {
        input.dataset.mossyBound = "1";
        input.addEventListener("change", () => mossyPlace(input.checked));
    }
    mossyPlace(input.checked);
});
