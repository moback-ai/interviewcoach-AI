import { useEffect, useRef } from 'react';
import { FETCH_CREDENTIALS, getAccessToken } from '../../lib/authClient';
import { getBackendOrigin } from '../../utils/apiConfig';

const AVATAR_CANVAS_SIZE = 96;

function buildMyAvatarUrl(cacheKey = 0) {
  // Must match ProfilePage upload/delete: /functions/v1/me/avatar
  // (not /api/functions/v1/... — that route does not exist).
  const path = `${getBackendOrigin()}/functions/v1/me/avatar`;
  return `${path}?t=${encodeURIComponent(String(cacheKey || 0))}`;
}

async function fetchMyAvatarBlob(cacheKey = 0) {
  const token = getAccessToken();
  const response = await fetch(buildMyAvatarUrl(cacheKey), {
    ...FETCH_CREDENTIALS,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    cache: 'no-store',
  });
  if (!response.ok) {
    throw new Error(`Failed to load avatar (${response.status})`);
  }
  return response.blob();
}

function drawBitmapOnCanvas(canvas, bitmap) {
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    return;
  }

  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const scale = Math.max(canvas.width / bitmap.width, canvas.height / bitmap.height);
  const width = bitmap.width * scale;
  const height = bitmap.height * scale;
  const x = (canvas.width - width) / 2;
  const y = (canvas.height - height) / 2;
  ctx.drawImage(bitmap, x, y, width, height);
}

export default function ProfileAvatarCanvas({
  previewFile = null,
  loadSavedAvatar = false,
  reloadKey = 0,
  className = '',
  onError = null,
  onLoad = null,
}) {
  const canvasRef = useRef(null);
  const onErrorRef = useRef(onError);
  const onLoadRef = useRef(onLoad);
  onErrorRef.current = onError;
  onLoadRef.current = onLoad;

  useEffect(() => {
    let active = true;
    let bitmap = null;

    const render = async () => {
      const canvas = canvasRef.current;
      if (!canvas) {
        return;
      }

      const ctx = canvas.getContext('2d');
      if (!ctx) {
        return;
      }

      ctx.clearRect(0, 0, canvas.width, canvas.height);

      try {
        if (previewFile) {
          bitmap = await createImageBitmap(previewFile);
          if (!active) {
            bitmap.close();
            return;
          }
          drawBitmapOnCanvas(canvas, bitmap);
          bitmap.close();
          bitmap = null;
          onLoadRef.current?.();
          return;
        }

        if (!loadSavedAvatar) {
          return;
        }

        const blob = await fetchMyAvatarBlob(reloadKey);
        if (!active) {
          return;
        }

        bitmap = await createImageBitmap(blob);
        if (!active) {
          bitmap.close();
          return;
        }

        drawBitmapOnCanvas(canvas, bitmap);
        bitmap.close();
        bitmap = null;
        onLoadRef.current?.();
      } catch {
        if (active && ctx) {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
        }
        if (active) {
          onErrorRef.current?.();
        }
      }
    };

    render();

    return () => {
      active = false;
      if (bitmap) {
        bitmap.close();
      }
    };
  }, [previewFile, loadSavedAvatar, reloadKey]);

  return (
    <canvas
      ref={canvasRef}
      width={AVATAR_CANVAS_SIZE}
      height={AVATAR_CANVAS_SIZE}
      className={className}
      role="img"
      aria-label="Profile"
    />
  );
}
