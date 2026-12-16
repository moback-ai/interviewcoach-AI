import { useEffect, useRef, useState, useCallback } from 'react';
import { io } from 'socket.io-client';
import { getAccessToken } from '../lib/authClient';
import { getBackendOrigin } from '../utils/apiConfig';

const FRAME_INTERVAL_MS = 333;
const MAX_FRAME_WIDTH = 320;
const JPEG_QUALITY = 0.5;

const resetTrackingState = (setters) => {
  setters.setIsConnected(false);
  setters.setIsCalibrated(false);
  setters.setIsLooking(true);
  setters.setError(null);
  setters.setReadyForCalibration(false);
  setters.setCalibrationMessage('');
};

export const useHeadTracking = (enabled = true, onCalibrationSuccess = null) => {
  const [isCalibrated, setIsCalibrated] = useState(false);
  const [isLooking, setIsLooking] = useState(true);
  const [isConnected, setIsConnected] = useState(false);
  const [error, setError] = useState(null);
  const [readyForCalibration, setReadyForCalibration] = useState(false);
  const [calibrationMessage, setCalibrationMessage] = useState('');

  const socketRef = useRef(null);
  const videoRef = useRef(null);
  const frameIntervalRef = useRef(null);
  const calibrateModeRef = useRef(false);
  const sendingFramesRef = useRef(true);
  const hasInitializedRef = useRef(false);
  const canvasRef = useRef(null);
  const enabledRef = useRef(enabled);
  const onCalibrationSuccessRef = useRef(onCalibrationSuccess);

  enabledRef.current = enabled;
  onCalibrationSuccessRef.current = onCalibrationSuccess;

  const captureFrame = useCallback(() => {
    const video = videoRef.current;
    if (!video?.videoWidth || !video?.videoHeight) {
      return null;
    }

    const scale = Math.min(1, MAX_FRAME_WIDTH / video.videoWidth);
    const width = Math.max(1, Math.round(video.videoWidth * scale));
    const height = Math.max(1, Math.round(video.videoHeight * scale));

    if (!canvasRef.current) {
      canvasRef.current = document.createElement('canvas');
    }
    const canvas = canvasRef.current;
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(video, 0, 0, width, height);
    return canvas.toDataURL('image/jpeg', JPEG_QUALITY);
  }, []);

  const stopFrameSending = useCallback(() => {
    if (frameIntervalRef.current) {
      clearInterval(frameIntervalRef.current);
      frameIntervalRef.current = null;
    }
  }, []);

  const disconnectSocket = useCallback(() => {
    stopFrameSending();
    sendingFramesRef.current = false;
    calibrateModeRef.current = false;
    hasInitializedRef.current = false;
    const socket = socketRef.current;
    socketRef.current = null;
    if (socket) {
      try {
        socket.removeAllListeners();
        socket.disconnect();
      } catch (_) {
        /* ignore */
      }
    }
    resetTrackingState({
      setIsConnected,
      setIsCalibrated,
      setIsLooking,
      setError,
      setReadyForCalibration,
      setCalibrationMessage,
    });
  }, [stopFrameSending]);

  const startFrameSending = useCallback(() => {
    if (!enabledRef.current || !socketRef.current || !sendingFramesRef.current) {
      return;
    }

    stopFrameSending();
    frameIntervalRef.current = setInterval(() => {
      if (!enabledRef.current || !sendingFramesRef.current || !socketRef.current || document.hidden) {
        return;
      }

      const img = captureFrame();
      if (!img) {
        return;
      }

      try {
        socketRef.current.emit('frame', {
          image: img,
          calibrate: calibrateModeRef.current,
        });
      } catch (sendError) {
        console.warn('Frame sending error:', sendError);
        stopFrameSending();
      }
    }, FRAME_INTERVAL_MS);
  }, [captureFrame, stopFrameSending]);

  const startCalibration = useCallback(() => {
    if (!enabledRef.current || !socketRef.current || calibrateModeRef.current) {
      return;
    }

    calibrateModeRef.current = true;
    setIsCalibrated(false);
    setReadyForCalibration(false);
    setCalibrationMessage('');

    setTimeout(() => {
      calibrateModeRef.current = false;
    }, 5000);
  }, []);

  const checkReadyForCalibration = useCallback(() => {
    if (!enabledRef.current || !socketRef.current) return false;
    return readyForCalibration;
  }, [readyForCalibration]);

  const pauseFrameSending = useCallback(() => {
    sendingFramesRef.current = false;
  }, []);

  const resumeFrameSending = useCallback(() => {
    sendingFramesRef.current = true;
    if (enabledRef.current && socketRef.current?.connected) {
      startFrameSending();
    }
  }, [startFrameSending]);

  const startMonitoring = useCallback(() => {
    if (enabledRef.current) {
      sendingFramesRef.current = true;
      startFrameSending();
    }
  }, [startFrameSending]);

  const stopMonitoring = useCallback(() => {
    stopFrameSending();
  }, [stopFrameSending]);

  const clearError = useCallback(() => {
    setError(null);
  }, []);

  useEffect(() => {
    if (!enabled) {
      disconnectSocket();
      return undefined;
    }

    sendingFramesRef.current = true;
    hasInitializedRef.current = false;

    const token = getAccessToken();
    const socket = io(getBackendOrigin() || window.location.origin, {
      transports: ['websocket', 'polling'],
      path: '/socket.io',
      timeout: 20000,
      forceNew: true,
      // Avoid reconnect spam that keeps flashing errors after failures / disable races.
      reconnection: false,
      withCredentials: true,
      auth: token ? { token } : {},
    });

    socket.on('connect', () => {
      if (!enabledRef.current) return;
      setIsConnected(true);
      setError(null);
      if (!hasInitializedRef.current) {
        socket.emit('reset_calibration');
        hasInitializedRef.current = true;
      }
      if (sendingFramesRef.current) {
        startFrameSending();
      }
    });

    socket.on('disconnect', () => {
      setIsConnected(false);
      stopFrameSending();
    });

    socket.on('connect_error', () => {
      if (!enabledRef.current) return;
      setError('Connection failed - Backend may not be running');
      setIsConnected(false);
    });

    socket.on('response', (data) => {
      if (!enabledRef.current) return;

      if (data.error) {
        setError(data.error);
        stopFrameSending();
        return;
      }

      setError(null);

      if (data.calibrated !== undefined) {
        if (data.calibrated) {
          setIsCalibrated(true);
          setReadyForCalibration(false);
          setCalibrationMessage('');
          onCalibrationSuccessRef.current?.();
        } else {
          setIsCalibrated(false);
        }
      }

      if (data.calibration_reset) {
        setIsCalibrated(false);
        setReadyForCalibration(false);
        setCalibrationMessage('');
      }

      if (data.ready_for_calibration !== undefined) {
        setReadyForCalibration(data.ready_for_calibration);
      }

      if (data.message) {
        setCalibrationMessage(data.message);
      }

      if (data.looking !== undefined) {
        setIsLooking(data.looking);
      }
    });

    socketRef.current = socket;

    return () => {
      stopFrameSending();
      try {
        socket.removeAllListeners();
        socket.disconnect();
      } catch (_) {
        /* ignore */
      }
      if (socketRef.current === socket) {
        socketRef.current = null;
      }
    };
  }, [enabled, disconnectSocket, startFrameSending, stopFrameSending]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden) {
        stopFrameSending();
      } else if (enabledRef.current && socketRef.current?.connected && sendingFramesRef.current) {
        startFrameSending();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [startFrameSending, stopFrameSending]);

  useEffect(
    () => () => {
      disconnectSocket();
    },
    [disconnectSocket]
  );

  return {
    isCalibrated,
    isLooking,
    isConnected,
    error,
    readyForCalibration,
    calibrationMessage,
    videoRef,
    startFrameSending,
    stopFrameSending,
    startCalibration,
    checkReadyForCalibration,
    pauseFrameSending,
    resumeFrameSending,
    captureFrame,
    startMonitoring,
    stopMonitoring,
    clearError,
  };
};
