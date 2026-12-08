self.addEventListener('message', async function (event) {
	var job = event.data || {};
	var bitmap = null;
	try {
		if (typeof createImageBitmap !== 'function' || typeof OffscreenCanvas !== 'function') {
			throw new Error('Este navegador no tiene herramientas para optimizar imágenes en segundo plano.');
		}
		bitmap = await createImageBitmap(job.file);
		if (!bitmap.width || !bitmap.height) throw new Error('No se pudieron leer las dimensiones de la imagen.');
		var scale = Math.min(1, job.maxSide / Math.max(bitmap.width, bitmap.height));
		var width = Math.max(1, Math.round(bitmap.width * scale));
		var height = Math.max(1, Math.round(bitmap.height * scale));
		var canvas = new OffscreenCanvas(width, height);
		var context = canvas.getContext('2d', {alpha: false});
		if (!context) throw new Error('No se pudo preparar la imagen para optimizarla.');
		context.fillStyle = '#fff';
		context.fillRect(0, 0, width, height);
		context.drawImage(bitmap, 0, 0, width, height);
		var blob = await canvas.convertToBlob({type: 'image/jpeg', quality: job.quality});
		if (!blob || !blob.size) throw new Error('No se pudo generar la imagen optimizada.');
		self.postMessage({
			id: job.id,
			blob: blob.size < job.file.size ? blob : null,
			useOriginal: blob.size >= job.file.size
		});
	} catch (error) {
		self.postMessage({
			id: job.id,
			error: error && error.message ? error.message : 'No se pudo optimizar la imagen.'
		});
	} finally {
		if (bitmap) bitmap.close();
	}
});
