(() => {
  const scan = document.querySelector('#scan');
  if (!scan) return;
  const dialog = document.querySelector('#camera'), video = dialog.querySelector('video');
  const status = dialog.querySelector('p'), input = document.querySelector('#expiry-search');
  let session = 0, library;

  async function reader(native = true) {
    if (native && window.BarcodeDetector) {
      try {
        const supported = await BarcodeDetector.getSupportedFormats();
        if (supported.includes('ean_13')) {
          const detector = new BarcodeDetector();
          let fallback;
          return async () => {
            if (!fallback) {
              try {
                return (await detector.detect(video))[0]?.rawValue;
              } catch {
                fallback = await reader(false);
              }
            }
            return fallback();
          };
        }
      } catch { /* El navegador no ofrece detección para esta cámara. */ }
    }
    library ??= new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = scan.dataset.reader;
      script.onload = resolve;
      script.onerror = () => { library = null; reject(new Error()); };
      document.head.append(script);
    });
    await library;
    const decoder = new ZXing.BrowserMultiFormatReader();
    return () => {
      try {
        return decoder.decode(video).getText();
      } catch (error) {
        if (!(error instanceof ZXing.NotFoundException || error instanceof ZXing.ChecksumException
            || error instanceof ZXing.FormatException)) throw error;
      }
    };
  }

  function stop(stream) {
    stream?.getTracks().forEach(track => track.stop());
  }
  function release() {
    session++;
    stop(video.srcObject);
    video.srcObject = null;
    video.hidden = true;
  }
  dialog.querySelector('button').onclick = () => dialog.close();
  dialog.onclose = () => { if (!dialog.open) release(); };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && dialog.open) { release(); dialog.close(); }
  });
  window.addEventListener('pagehide', () => { release(); dialog.close(); });
  scan.onclick = async () => {
    const id = ++session;
    const active = () => id === session && dialog.open;
    dialog.showModal();
    const manual = ' Escribí el código a mano.';
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      status.textContent = 'Para usar la cámara necesitás HTTPS y un navegador compatible.' + manual;
      return;
    }
    status.textContent = 'Permití el acceso a la cámara.';
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {facingMode: {ideal: 'environment'}}, audio: false
      });
      if (!active()) return stop(stream);
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      if (!active()) return;
      const decode = await reader();
      if (!active()) return;
      status.textContent = 'Centrá el código de barras.';
      while (active()) {
        const code = await decode();
        if (!active()) return;
        if (code) {
          dialog.close();
          input.value = code;
          input.focus();
          input.dispatchEvent(new Event('input', {bubbles: true}));
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 180));
      }
    } catch (error) {
      if (!active()) return;
      release();
      status.textContent = (error.name === 'NotAllowedError'
        ? 'Sin permiso para usar la cámara.' : 'No pudimos iniciar el lector.') + manual;
    }
  };
})();
