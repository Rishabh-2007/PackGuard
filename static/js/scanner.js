(() => {
  // Camera + image barcode scanner (runs only on /scan)
  const readerEl = document.getElementById("reader");
  const startBtn = document.getElementById("start-scan-btn");
  const stopBtn = document.getElementById("stop-scan-btn");
  const fileInput = document.getElementById("barcode-file-input");
  const statusEl = document.getElementById("scan-status");

  if (readerEl && typeof Html5Qrcode !== "undefined") {
    const barcodeFormats = typeof Html5QrcodeSupportedFormats !== "undefined"
      ? [
          Html5QrcodeSupportedFormats.EAN_13,
          Html5QrcodeSupportedFormats.EAN_8,
          Html5QrcodeSupportedFormats.UPC_A,
          Html5QrcodeSupportedFormats.UPC_E,
          Html5QrcodeSupportedFormats.CODE_128,
        ].filter((format) => format !== undefined)
      : [];
    const scanner = barcodeFormats.length
      ? new Html5Qrcode("reader", { formatsToSupport: barcodeFormats })
      : new Html5Qrcode("reader");
    let running = false;
    let uploadPreviewUrl = null;
    const uploadPreview = document.createElement("img");
    uploadPreview.alt = "Uploaded barcode preview";
    uploadPreview.style.cssText = "display:none; width:100%; max-height:240px; object-fit:contain; margin:0.5rem 0;";
    readerEl.parentNode.insertBefore(uploadPreview, readerEl.nextSibling);

    const showUploadPreview = (file) => {
      if (uploadPreviewUrl) URL.revokeObjectURL(uploadPreviewUrl);
      uploadPreviewUrl = URL.createObjectURL(file);
      uploadPreview.src = uploadPreviewUrl;
      uploadPreview.style.display = "block";
      readerEl.style.display = "none";
    };

    const hideUploadPreview = () => {
      if (uploadPreviewUrl) URL.revokeObjectURL(uploadPreviewUrl);
      uploadPreviewUrl = null;
      uploadPreview.removeAttribute("src");
      uploadPreview.style.display = "none";
      readerEl.style.display = "";
    };

    const loadBarcodeImage = async (file) => {
      if (typeof createImageBitmap === "function") {
        try {
          const bitmap = await createImageBitmap(file);
          return {
            source: bitmap,
            width: bitmap.width,
            height: bitmap.height,
            close: () => bitmap.close(),
          };
        } catch (err) {
          console.warn("Barcode image bitmap decode failed; retrying with an image element.", err);
        }
      }

      const objectUrl = URL.createObjectURL(file);
      try {
        const image = await new Promise((resolve, reject) => {
          const element = new Image();
          element.onload = () => resolve(element);
          element.onerror = () => reject(new Error("Browser could not decode the uploaded image."));
          element.src = objectUrl;
        });
        return {
          source: image,
          width: image.naturalWidth,
          height: image.naturalHeight,
          close: () => URL.revokeObjectURL(objectUrl),
        };
      } catch (err) {
        URL.revokeObjectURL(objectUrl);
        throw err;
      }
    };

    const makePaddedPng = async (image, scale, thresholded, trimBorder = false) => {
      if (!image.width || !image.height) {
        throw new Error("Uploaded barcode image has invalid dimensions.");
      }

      const maxDimension = 4096;
      const actualScale = Math.min(
        scale,
        maxDimension / image.width,
        maxDimension / image.height
      );
      const contentWidth = Math.max(1, Math.round(image.width * actualScale));
      const contentHeight = Math.max(1, Math.round(image.height * actualScale));
      const margin = 48;
      const sourceBorderTrim = trimBorder
        ? Math.min(7 / actualScale, Math.floor(Math.min(image.width, image.height) / 4))
        : 0;
      const sourceWidth = image.width - sourceBorderTrim * 2;
      const sourceHeight = image.height - sourceBorderTrim * 2;
      const canvas = document.createElement("canvas");
      canvas.width = contentWidth + margin * 2;
      canvas.height = contentHeight + margin * 2;

      const context = canvas.getContext("2d", { willReadFrequently: thresholded });
      if (!context) throw new Error("Could not prepare barcode image.");
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(
        image.source,
        sourceBorderTrim,
        sourceBorderTrim,
        sourceWidth,
        sourceHeight,
        margin,
        margin,
        contentWidth,
        contentHeight
      );

      if (thresholded) {
        const pixels = context.getImageData(margin, margin, contentWidth, contentHeight);
        const histogram = new Uint32Array(256);
        const grayValues = new Uint8Array(contentWidth * contentHeight);
        for (let index = 0, pixel = 0; index < pixels.data.length; index += 4, pixel += 1) {
          const gray = Math.round(
            pixels.data[index] * 0.299 +
            pixels.data[index + 1] * 0.587 +
            pixels.data[index + 2] * 0.114
          );
          grayValues[pixel] = gray;
          histogram[gray] += 1;
        }

        const pixelCount = grayValues.length;
        let total = 0;
        for (let value = 0; value < histogram.length; value += 1) {
          total += value * histogram[value];
        }
        let backgroundWeight = 0;
        let backgroundSum = 0;
        let bestVariance = -1;
        let threshold = 160;
        for (let value = 0; value < histogram.length; value += 1) {
          backgroundWeight += histogram[value];
          if (!backgroundWeight) continue;
          const foregroundWeight = pixelCount - backgroundWeight;
          if (!foregroundWeight) break;
          backgroundSum += value * histogram[value];
          const backgroundMean = backgroundSum / backgroundWeight;
          const foregroundMean = (total - backgroundSum) / foregroundWeight;
          const variance = backgroundWeight * foregroundWeight *
            (backgroundMean - foregroundMean) ** 2;
          if (variance > bestVariance) {
            bestVariance = variance;
            threshold = value;
          }
        }

        for (let index = 0; index < grayValues.length; index += 1) {
          const value = grayValues[index] >= threshold ? 255 : 0;
          const pixelIndex = index * 4;
          pixels.data[pixelIndex] = value;
          pixels.data[pixelIndex + 1] = value;
          pixels.data[pixelIndex + 2] = value;
          pixels.data[pixelIndex + 3] = 255;
        }
        context.putImageData(pixels, margin, margin);
      }

      const pngBlob = await new Promise((resolve, reject) => {
        canvas.toBlob((blob) => {
          if (blob) resolve(blob);
          else reject(new Error("Could not convert barcode image to PNG."));
        }, "image/png");
      });
      return new File([pngBlob], "barcode.png", { type: "image/png" });
    };

    const makeBarsOnlyPng = async (image) => {
      if (!image.width || !image.height) {
        throw new Error("Uploaded barcode image has invalid dimensions.");
      }

      const maxDimension = 4096;
      const scale = Math.min(1, maxDimension / image.width, maxDimension / image.height);
      const sourceBorderTrim = Math.min(
        7 / scale,
        Math.floor(Math.min(image.width, image.height) / 4)
      );
      const sourceWidth = image.width - sourceBorderTrim * 2;
      const sourceHeight = Math.max(1, image.height * 0.68 - sourceBorderTrim * 2);
      const contentWidth = Math.max(1, Math.round(sourceWidth * scale));
      const contentHeight = Math.max(1, Math.round(sourceHeight * scale));
      const margin = 48;
      const canvas = document.createElement("canvas");
      canvas.width = contentWidth + margin * 2;
      canvas.height = contentHeight + margin * 2;

      const context = canvas.getContext("2d");
      if (!context) throw new Error("Could not prepare bars-only barcode image.");
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(
        image.source,
        sourceBorderTrim,
        sourceBorderTrim,
        sourceWidth,
        sourceHeight,
        margin,
        margin,
        contentWidth,
        contentHeight
      );

      const pngBlob = await new Promise((resolve, reject) => {
        canvas.toBlob((blob) => {
          if (blob) resolve(blob);
          else reject(new Error("Could not convert bars-only barcode image to PNG."));
        }, "image/png");
      });
      return new File([pngBlob], "barcode-bars.png", { type: "image/png" });
    };

    const detectWithBarcodeDetector = async (image) => {
      if (typeof BarcodeDetector === "undefined") {
        throw new Error("BarcodeDetector is not supported by this browser.");
      }
      const formats = await BarcodeDetector.getSupportedFormats();
      const detector = new BarcodeDetector({ formats });
      const results = await detector.detect(image.source);
      const result = results.find((candidate) => candidate.rawValue);
      if (!result) throw new Error("BarcodeDetector found no barcode.");
      return result.rawValue;
    };

    const goToAudit = (decodedText) => {
      const clean = decodedText.trim();
      if (!clean) return;
      hideUploadPreview();
      if (statusEl) statusEl.textContent = `Detected ${clean}, opening audit...`;
      window.location.href = `/audit/${encodeURIComponent(clean)}`;
    };

    const populateManualBarcode = (barcode) => {
      const barcodeInput = document.getElementById("barcode-input");
      const manualForm = document.getElementById("manual-barcode-form");
      if (barcodeInput) barcodeInput.value = barcode;
      if (manualForm && typeof manualForm.requestSubmit === "function") {
        hideUploadPreview();
        manualForm.requestSubmit();
      } else {
        goToAudit(barcode);
      }
    };

    if (startBtn && stopBtn) {
      startBtn.addEventListener("click", async () => {
        if (running) return;
        hideUploadPreview();
        try {
          await scanner.start(
            { facingMode: "environment" },
            { fps: 10, qrbox: { width: 240, height: 140 } },
            async (decodedText) => {
              await scanner.stop();
              running = false;
              goToAudit(decodedText);
            }
          );
          running = true;
          startBtn.disabled = true;
          stopBtn.disabled = false;
          if (statusEl) statusEl.textContent = "Camera active — align barcode inside box.";
        } catch (err) {
          if (statusEl) statusEl.textContent = "Camera unavailable — upload an image or enter barcode manually.";
        }
      });

      stopBtn.addEventListener("click", async () => {
        if (!running) return;
        await scanner.stop();
        running = false;
        startBtn.disabled = false;
        stopBtn.disabled = true;
        if (statusEl) statusEl.textContent = "Camera stopped.";
      });
    }

    if (fileInput) {
      fileInput.addEventListener("change", async (e) => {
        const file = e.target.files && e.target.files[0];
        if (!file) return;
        const failures = [];
        const tryDecode = async (passName, imageFile) => {
          try {
            const decodedText = await scanner.scanFile(imageFile, false);
            if (!decodedText || !decodedText.trim()) {
              throw new Error("Decoder returned an empty barcode value.");
            }
            return decodedText;
          } catch (err) {
            console.error(`Barcode upload decode pass failed: ${passName}`, err);
            failures.push(`${passName}: ${err && err.message ? err.message : String(err)}`);
            return null;
          }
        };

        try {
          if (running) {
            await scanner.stop();
            running = false;
            if (startBtn) startBtn.disabled = false;
            if (stopBtn) stopBtn.disabled = true;
          }
          showUploadPreview(file);
          if (statusEl) statusEl.textContent = "Reading barcode...";
          let decodedText = await tryDecode("Original File", file);
          if (decodedText) {
            goToAudit(decodedText);
            return;
          }

          let image;
          try {
            image = await loadBarcodeImage(file);
          } catch (err) {
            console.error("Barcode upload preprocessing failed: Source Image", err);
            failures.push(`Source Image: ${err && err.message ? err.message : String(err)}`);
          }

          if (image) {
            try {
              let paddedPng;
              try {
                paddedPng = await makePaddedPng(image, 1, false);
                decodedText = await tryDecode("48px White-Padded PNG", paddedPng);
              } catch (err) {
                console.error("Barcode upload decode pass failed: 48px White-Padded PNG", err);
                failures.push(`48px White-Padded PNG: ${err && err.message ? err.message : String(err)}`);
              }
              if (!decodedText) {
                try {
                  const trimmedPng = await makePaddedPng(image, 1, false, true);
                  decodedText = await tryDecode(
                    "7px Border-Trimmed + 48px White-Padded PNG",
                    trimmedPng
                  );
                } catch (err) {
                  console.error(
                    "Barcode upload decode pass failed: 7px Border-Trimmed + 48px White-Padded PNG",
                    err
                  );
                  failures.push(
                    `7px Border-Trimmed + 48px White-Padded PNG: ${err && err.message ? err.message : String(err)}`
                  );
                }
              }
              if (!decodedText) {
                try {
                  const thresholdedPng = await makePaddedPng(image, 1, true);
                  decodedText = await tryDecode(
                    "Grayscale + High-Contrast Thresholded PNG",
                    thresholdedPng
                  );
                } catch (err) {
                  console.error(
                    "Barcode upload decode pass failed: Grayscale + High-Contrast Thresholded PNG",
                    err
                  );
                  failures.push(
                    `Grayscale + High-Contrast Thresholded PNG: ${err && err.message ? err.message : String(err)}`
                  );
                }
              }
              if (!decodedText) {
                try {
                  const barsOnlyPng = await makeBarsOnlyPng(image);
                  decodedText = await tryDecode(
                    "Top 68% Bars-Only Crop, 7px Trim + 48px White Quiet Zone",
                    barsOnlyPng
                  );
                } catch (err) {
                  console.error(
                    "Barcode upload decode pass failed: Top 68% Bars-Only Crop, 7px Trim + 48px White Quiet Zone",
                    err
                  );
                  failures.push(
                    `Top 68% Bars-Only Crop, 7px Trim + 48px White Quiet Zone: ${err && err.message ? err.message : String(err)}`
                  );
                }
              }
              if (!decodedText) {
                try {
                  decodedText = await detectWithBarcodeDetector(image);
                } catch (err) {
                  console.error("Barcode upload decode pass failed: BarcodeDetector Fallback", err);
                  failures.push(`BarcodeDetector Fallback: ${err && err.message ? err.message : String(err)}`);
                }
              }
              if (!decodedText) {
                try {
                  const upscaledPng = await makePaddedPng(image, 2, false);
                  decodedText = await tryDecode("2x Upscaled PNG Fallback", upscaledPng);
                } catch (err) {
                  console.error("Barcode upload decode pass failed: 2x Upscaled PNG Fallback", err);
                  failures.push(`2x Upscaled PNG Fallback: ${err && err.message ? err.message : String(err)}`);
                }
              }
            } finally {
              image.close();
            }
          }

          if (!decodedText) {
            try {
              if (statusEl) statusEl.textContent = "Browser scan failed; trying image barcode recognition...";
              const formData = new FormData();
              formData.append("barcode_image", file);
              const response = await fetch("/api/scan-barcode-image", {
                method: "POST",
                body: formData,
              });
              let result;
              try {
                result = await response.json();
              } catch {
                throw new Error("Barcode scan endpoint returned invalid JSON.");
              }
              if (!response.ok || !result.success) {
                throw new Error(result.error || `Barcode scan request failed (${response.status}).`);
              }
              if (!/^(?:\d{8}|\d{12}|\d{13}|\d{14})$/.test(result.barcode || "")) {
                throw new Error("Barcode scan endpoint returned an invalid barcode.");
              }
              populateManualBarcode(result.barcode);
              return;
            } catch (err) {
              console.error("Barcode upload decode pass failed: Server Vision Fallback", err);
              failures.push(`Server Vision Fallback: ${err && err.message ? err.message : String(err)}`);
            }
          }

          if (decodedText) {
            goToAudit(decodedText);
          } else {
            console.error("Barcode upload failed after all decoding passes.", {
              name: file.name,
              type: file.type,
              size: file.size,
              failures,
            });
            if (statusEl) {
              statusEl.textContent = "Could not read a barcode from that image. Try a closer crop or enter manually.";
            }
          }
        } catch (err) {
          console.error("Barcode upload processing failed: Unexpected Error", {
            name: file.name,
            type: file.type,
            size: file.size,
            error: err,
          });
          if (statusEl) {
            statusEl.textContent = "Could not read a barcode from that image. Try a closer crop or enter manually.";
          }
        } finally {
          fileInput.value = "";
        }
      });
    }
  }

  // Portion slider + pantry decay toggle (runs on /audit)
  const slider = document.getElementById("portion-slider");
  const gramsLabel = document.getElementById("portion-grams-label");
  const pctLabel = document.getElementById("portion-pct-label");
  const storeCheckbox = document.getElementById("store-remaining");
  const pantryFields = document.getElementById("pantry-fields");

  if (slider && gramsLabel && pctLabel) {
    const packWeight = parseFloat(slider.dataset.packWeight || "100") || 100;
    const syncSlider = () => {
      const grams = parseFloat(slider.value || "0");
      const pct = Math.round((grams / packWeight) * 100);
      gramsLabel.textContent = `${grams}g`;
      pctLabel.textContent = `${pct}%`;
    };
    slider.addEventListener("input", syncSlider);
    syncSlider();
  }

  if (storeCheckbox && pantryFields) {
    const togglePantry = () => {
      pantryFields.style.display = storeCheckbox.checked ? "flex" : "none";
    };
    storeCheckbox.addEventListener("change", togglePantry);
    togglePantry();
  }
})();
