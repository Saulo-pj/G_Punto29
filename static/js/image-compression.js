(function (global) {
	'use strict';

	var scriptUrl = document.currentScript && document.currentScript.src;
	var worker = null;
	var nextJobId = 0;
	var jobs = new Map();

	function rejectJobs(error) {
		var failedWorker = worker;
		worker = null;
		jobs.forEach(function (job) { job.reject(error); });
		jobs.clear();
		if (failedWorker) failedWorker.terminate();
	}

	function getWorker() {
		if (!global.Worker) throw new Error('Este navegador no permite optimizar imágenes en segundo plano.');
		if (!scriptUrl) throw new Error('No se pudo determinar la ubicación del optimizador de imágenes.');
		if (!worker) {
			worker = new global.Worker(new URL('image-compression-worker.js', scriptUrl));
			worker.addEventListener('message', function (event) {
				var result = event.data || {};
				var job = jobs.get(result.id);
				if (!job) return;
				jobs.delete(result.id);
				if (result.error) {
					job.reject(new Error(result.error));
					return;
				}
				if (!result.useOriginal && !(result.blob instanceof Blob)) {
					job.reject(new Error('El optimizador no devolvió una imagen válida.'));
					return;
				}
				if (result.useOriginal) {
					job.resolve(job.original);
					return;
				}
				var name = job.original.name.replace(/\.[^.]+$/, '') || 'comprobante';
				job.resolve(new File([result.blob], name + '.jpg', {
					type: 'image/jpeg',
					lastModified: job.original.lastModified
				}));
			});
			worker.addEventListener('error', function (event) {
				event.preventDefault();
				rejectJobs(new Error('Falló la optimización en segundo plano. Vuelve a intentarlo.'));
			});
			worker.addEventListener('messageerror', function () {
				rejectJobs(new Error('No se pudo leer el resultado de la optimización.'));
			});
		}
		return worker;
	}

	global.comprimirImagen = function (file, options) {
		if (!file || !/^image\/(jpeg|png|webp)$/.test(file.type)) {
			return Promise.reject(new Error('Selecciona una imagen JPG, PNG o WEBP para optimizar.'));
		}
		var settings = options || {};
		var maxSide = Number(settings.maxSide) || 1600;
		var quality = Number(settings.quality);
		if (!Number.isFinite(quality)) quality = 0.8;
		if (!Number.isFinite(maxSide) || maxSide < 1 || quality <= 0 || quality > 1) {
			return Promise.reject(new Error('La configuración de optimización de imagen no es válida.'));
		}
		return new Promise(function (resolve, reject) {
			var id = ++nextJobId;
			try {
				var imageWorker = getWorker();
				jobs.set(id, {resolve: resolve, reject: reject, original: file});
				imageWorker.postMessage({id: id, file: file, maxSide: maxSide, quality: quality});
			} catch (error) {
				jobs.delete(id);
				reject(error);
			}
		});
	};
})(window);
