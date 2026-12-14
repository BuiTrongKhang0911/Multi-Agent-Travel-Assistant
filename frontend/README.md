# Android client

The client uses React Native, Expo Router and TypeScript. It presents the backend's task results as separate cards and uses MapLibre with OpenFreeMap tiles to display places and routes.

## User workflows

- **Chat.** Ask for recommendations, place details or an itinerary. Follow task progress, select a branch when a place name is ambiguous, and ask follow-up questions. The app retains the pending job ID across restarts. Save a conversation to reopen it later.
- **Explore a route.** Select a day and tap a stop on the map. Reorder stops using the handles or arrows, then compare travel time and distance with the original route. Both routes use the same travel matrix.
- **Replace a stop.** Search by name or request alternatives of the same type. Preview the revised times and costs before confirming. The preview keeps the other stops in order and can reject a replacement that conflicts with opening hours or a meal at the original stop.
- **Manage trips.** Guests store trips on the device. Signed-in users can save new trips to their account. Budget, pace and other preferences are entered in chat.

The bundled sample includes a travel matrix for testing route changes without the API. Map tiles require network access. Street-level routing also requires the API and OSRM. Route comparison checks opening hours, meals and return time where available. Older trips may lack the original constraints needed for full validation.

## Code layout

| Path | Responsibility |
| --- | --- |
| [src/app](src/app/) | Expo Router routes and layouts |
| [TravelApp.tsx](src/TravelApp.tsx) | Screen coordination and session state |
| [chat](src/features/chat/) | Messages, task progress and history |
| [itinerary](src/features/itinerary/) | Maps, route comparison and stop replacement |
| [saved-trips](src/features/saved-trips/) | Saved itineraries |
| [account](src/features/account/) | Registration, sign-in and session management |
| [shared](src/shared/) | HTTP client, shared types and UI components |

## Build and run

Start the [backend](../backend/README.md) first. Install Node.js (24 recommended), a JDK and the Android SDK. Set `JAVA_HOME` and `ANDROID_HOME`, install the NDK and CMake versions required by Expo, and start an emulator or connect a device.

Run from the repository root in PowerShell.

```powershell
Set-Location .\frontend
npm.cmd ci --ignore-scripts
npm.cmd run typecheck
npm.cmd run android
```

The development build uses `http://10.0.2.2:8765` on the Android emulator. For a physical device, bind the API to an interface reachable from the phone and set `EXPO_PUBLIC_API_URL` before starting Metro or building. Release builds require HTTPS. Keep Gemini credentials on the server.

## Manual checks

1. Ask for two cafés near a landmark and confirm both appear on the map.
2. Ask about the second café, save the chat and reopen it from history.
3. Reorder two stops in the sample itinerary, compare routes and reopen the saved trip.
4. Try replacing an evening stop with a museum that closes earlier. Check that the preview explains any conflict before applying changes.

[Saigon Central Post Office photograph](https://commons.wikimedia.org/wiki/File:Saigon_Central_Post_Office_-_Ho_Chi_Minh_City,_Vietnam_-_DSC01151.JPG) by Daderot, CC0.
