// Photos for the chat page: pick or take photos, shrink them, show them.
// On a phone the photo button offers the camera or the photo library.
//
// Each photo is redrawn as a JPEG about 1600 px on its long side before it's
// sent: smaller to send and store, and as much as the model looks at anyway.
// Redrawing also turns an iPhone's HEIC photo into a JPEG the server takes.

const Photos = (() => {
  const LONG_SIDE = 1568;
  const MAX = 4;            // per message; the server says the same
  let pending = [];         // [{ media_type, data (base64), url (for showing) }]

  const tray = () => document.getElementById("photo-tray");

  function load(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("That photo couldn't be opened.")); };
      img.src = url;
    });
  }

  async function shrink(file) {
    const img = await load(file);
    const scale = Math.min(1, LONG_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    const url = canvas.toDataURL("image/jpeg", 0.85);
    return { media_type: "image/jpeg", data: url.slice(url.indexOf(",") + 1), url };
  }

  function drawTray() {
    tray().hidden = pending.length === 0;
    tray().replaceChildren(...pending.map((photo, i) => {
      const chip = document.createElement("div");
      chip.className = "photo-chip";
      const img = document.createElement("img");
      img.src = photo.url;
      img.alt = "Photo to send";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "Remove photo");
      remove.onclick = () => { pending.splice(i, 1); drawTray(); };
      chip.append(img, remove);
      return chip;
    }));
  }

  async function add(files, onError) {
    for (const file of files) {
      if (pending.length >= MAX) { onError(`Send up to ${MAX} photos at a time.`); break; }
      try { pending.push(await shrink(file)); } catch (err) { onError(err.message); }
    }
    drawTray();
  }

  // A sent or saved photo in the conversation, on the person's side.
  function bubble(src) {
    const img = document.createElement("img");
    img.className = "photo user";
    img.src = src;
    img.alt = "Photo";
    img.loading = "lazy";
    return img;
  }

  return {
    // Wire the photo button; onError shows a message on the page.
    init(onError) {
      const input = document.getElementById("photo-input");
      input.onchange = async () => {
        const files = [...input.files];
        input.value = "";   // so the same photo can be picked again
        await add(files, onError);
      };
    },
    count: () => pending.length,
    // The photos to send, and empty the tray.
    take() {
      const taken = pending;
      pending = [];
      drawTray();
      return taken;
    },
    clear() { pending = []; drawTray(); },
    bubble,
  };
})();
