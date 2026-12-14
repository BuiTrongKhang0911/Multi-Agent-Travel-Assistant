import React, { useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { Camera, GeoJSONSource, Layer, Map as NativeMap, Marker } from '@maplibre/maplibre-react-native';

import type { Coordinate, MapPlace } from '../types/map';

export type MapProps = {
  places: MapPlace[];
  onSelect?: (id: string) => void;
  selectedId?: string;
  plannerLine?: Coordinate[];
  manualLine?: Coordinate[];
};

const styleURL = 'https://tiles.openfreemap.org/styles/liberty';

function RouteLine({ id, coordinates, manual }: { id: string; coordinates?: Coordinate[]; manual?: boolean }) {
  if (!coordinates || coordinates.length < 2) return null;
  return (
    <GeoJSONSource id={id} data={{ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates } }}>
      <Layer id={id + '-line'} type="line" paint={manual
        ? { 'line-color': '#a73513', 'line-width': 3, 'line-dasharray': [2, 2] }
        : { 'line-color': '#006b57', 'line-width': 6, 'line-opacity': 0.85 }} />
    </GeoJSONSource>
  );
}

export function PlaceMap({ places, onSelect, selectedId, plannerLine, manualLine }: MapProps) {
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const valid = places.filter(p => Number.isFinite(p.latitude) && Number.isFinite(p.longitude));
  if (!valid.length) return null;
  const lat = valid.map(p => p.latitude);
  const lon = valid.map(p => p.longitude);
  const bounds: [number, number, number, number] = [Math.min(...lon), Math.min(...lat), Math.max(...lon), Math.max(...lat)];
  const single = bounds[0] === bounds[2] && bounds[1] === bounds[3];
  return (
    <View style={styles.frame}>
      <NativeMap key={attempt} mapStyle={styleURL} style={StyleSheet.absoluteFill} touchPitch={false}
        onDidFinishLoadingMap={() => setStatus('ready')} onDidFailLoadingMap={() => setStatus('error')}>
        <Camera key={bounds.join('/')} initialViewState={single
          ? { center: [lon[0], lat[0]], zoom: 15 }
          : { bounds, padding: { top: 42, left: 38, right: 38, bottom: 48 } }} />
        <RouteLine id="planning" coordinates={plannerLine} />
        <RouteLine id="manual" coordinates={manualLine} manual />
        {valid.map((p, i) => (
          <Marker key={p._id} id={'place-' + p._id} lngLat={[p.longitude, p.latitude]} onPress={() => onSelect?.(p._id)}>
            <View accessible accessibilityLabel={p.name} style={[styles.pin, p._id === selectedId && styles.selected]}>
              <Text style={styles.pinText}>{p.label ?? i + 1}</Text>
            </View>
          </Marker>
        ))}
      </NativeMap>
      {status === 'loading' && <ActivityIndicator accessibilityLabel="Đang tải bản đồ" style={styles.progress} color="#006b57" />}
      {status === 'error' && <Pressable accessibilityRole="button" style={styles.retry}
        onPress={() => { setStatus('loading'); setAttempt(x => x + 1); }}>
        <Text style={styles.retryText}>Chưa tải được bản đồ nền · Thử lại</Text>
      </Pressable>}
    </View>
  );
}

const styles = StyleSheet.create({
  frame: { height: 278, width: '100%', backgroundColor: '#e3eae2', borderRadius: 16, overflow: 'hidden' },
  pin: { minWidth: 32, minHeight: 32, borderRadius: 22, alignItems: 'center', justifyContent: 'center',
    backgroundColor: '#103d36', borderWidth: 2, borderColor: '#fff' },
  selected: { backgroundColor: '#9f390f', borderWidth: 3 },
  pinText: { fontWeight: '700', color: '#fff', fontSize: 14 },
  progress: { position: 'absolute', top: 12, left: 12 },
  retry: { position: 'absolute', left: 10, right: 10, top: 10, minHeight: 48, justifyContent: 'center',
    alignItems: 'center', backgroundColor: '#fff', borderRadius: 8 },
  retryText: { color: '#103d36', fontWeight: '600' },
});
