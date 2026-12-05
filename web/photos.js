// Photos and files for the chat page: pick or take photos, shrink them,
// show them. On a phone the button offers the camera, the photo library or
// Files, so a schedule PDF or CSV can come along too. Files are sent as
// they are (the server reads their text); photos are shrunk first.
//
// Each photo is redrawn as a JPEG about 1600 px on its long side before it's
// sent: smaller to send and store, and as much as the model looks at anyway.
// Redrawing also turns an iPhone's HEIC photo into a JPEG the server takes.

const Photos = (() => {
  const LONG_SIDE = 1568;
  const MAX = 4;            // per message; the server says the same
  let pending = [];         // [{ media_type, data (base64), url (for showing) }]
  let loading = 0;          // photos still being shrunk, shown as blank tiles
  let files = [];           // [{ name, media_type, data (base64) }]
  const MAX_FILES = 2;      // per message; the server says the same
  const FILE_BYTES = 10 * 1024 * 1024;
  const FILE_TYPES = { pdf: "application/pdf", csv: "text/csv", txt: "text/plain" };

  const tray = () => document.getElementById("photo-tray");

  const TAKES = ["image/jpeg", "image/png", "image/webp", "image/gif"];  // what the server takes
  const MAX_BYTES = 5 * 1024 * 1024;

  function load(url) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("That photo couldn't be opened."));
      img.src = url;
    });
  }

  function readAsDataURL(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error("That photo couldn't be read."));
      reader.readAsDataURL(file);
    });
  }

  function asPhoto(url) {
    const media_type = url.slice(5, url.indexOf(";"));
    return { media_type, data: url.slice(url.indexOf(",") + 1), url };
  }

  async function shrink(file) {
    const blobUrl = URL.createObjectURL(file);
    try {
      const img = await load(blobUrl);
      const scale = Math.min(1, LONG_SIDE / Math.max(img.naturalWidth, img.naturalHeight, 1));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
      canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      const url = canvas.toDataURL("image/jpeg", 0.85);
      if (!url.startsWith("data:image/jpeg")) throw new Error("That photo couldn't be shrunk.");
      return asPhoto(url);
    } catch (err) {
      // Couldn't redraw it: send it as it is, if the server takes it.
      if (TAKES.includes(file.type) && file.size <= MAX_BYTES) return asPhoto(await readAsDataURL(file));
      throw err;
    } finally {
      URL.revokeObjectURL(blobUrl);
    }
  }

  // A file the server reads (PDF, CSV, text), or null for a photo.
  function fileType(file) {
    const ending = (file.name.split(".").pop() || "").toLowerCase();
    if (Object.values(FILE_TYPES).includes(file.type)) return file.type;
    return FILE_TYPES[ending] || null;
  }

  async function addFile(file, media_type) {
    if (files.length >= MAX_FILES) throw new Error(`Send up to ${MAX_FILES} files at a time.`);
    if (file.size > FILE_BYTES) throw new Error(`${file.name} is too big. Keep it under 10 MB.`);
    const url = await readAsDataURL(file);
    files.push({ name: file.name, media_type, data: url.slice(url.indexOf(",") + 1) });
  }

  function fileChip(name, i) {
    const chip = document.createElement("div");
    chip.className = "photo-chip file";
    const label = document.createElement("span");
    label.textContent = `📄 ${name}`;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Remove ${name}`);
    remove.onclick = () => { files.splice(i, 1); drawTray(); };
    chip.append(label, remove);
    return chip;
  }

  function drawTray() {
    const count = document.getElementById("photo-count");
    const total = pending.length + files.length;
    if (count) {
      count.hidden = total === 0;
      count.textContent = total;
    }
    tray().hidden = total + loading === 0;
    const tiles = pending.map((photo, i) => {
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
    });
    for (let i = 0; i < loading; i++) {
      const tile = document.createElement("div");
      tile.className = "photo-chip loading";
      tile.setAttribute("aria-label", "Adding photo");
      tiles.push(tile);
    }
    tiles.push(...files.map((file, i) => fileChip(file.name, i)));
    tray().replaceChildren(...tiles);
  }

  async function add(picked, onError) {
    const photos = [];
    for (const file of picked) {
      const media_type = fileType(file);
      if (!media_type) { photos.push(file); continue; }
      try { await addFile(file, media_type); } catch (err) { onError(err.message); }
    }
    drawTray();
    const room = MAX - pending.length;
    if (photos.length > room) onError(`Send up to ${MAX} photos at a time.`);
    const batch = photos.slice(0, Math.max(room, 0));
    loading = batch.length;
    drawTray();
    for (const file of batch) {
      try { pending.push(await shrink(file)); } catch (err) { onError(err.message); }
      loading--;
      drawTray();
    }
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
      input.addEventListener("change", async () => {
        try {
          const files = Array.from(input.files || []);
          if (!files.length) return;
          await add(files, onError);
        } catch (err) {
          loading = 0;
          drawTray();
          onError(`That photo didn't attach: ${err.message}`);
        } finally {
          input.value = "";   // so the same photo can be picked again
        }
      });
    },
    count: () => pending.length + files.length,
    loading: () => loading > 0,
    // The photos to send, and empty the tray.
    take() {
      const taken = pending;
      pending = [];
      drawTray();
      return taken;
    },
    // The files to send (sent as they are), and empty them from the tray.
    takeFiles() {
      const taken = files;
      files = [];
      drawTray();
      return taken;
    },
    clear() { pending = []; files = []; drawTray(); },
    bubble,
  };
})();
