import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:provider/provider.dart';
import 'package:plane_travel_app/main.dart';
import 'package:plane_travel_app/models/models.dart';
import 'package:plane_travel_app/providers/app_state.dart';
import 'package:plane_travel_app/services/api_service.dart';
import 'package:plane_travel_app/services/session_storage.dart';
import 'package:plane_travel_app/widgets/app_network_image.dart';

void main() {
  testWidgets('PlanETravelApp cold boot starts unauthenticated', (WidgetTester tester) async {
    final storage = InMemorySessionStorage();
    final state = AppState(
      sessionStorage: storage,
      autoFetchOnStart: false,
    );

    expect(state.isAuthenticated, isFalse);
    expect(state.currentUser, isNull);

    await tester.pumpWidget(
      ChangeNotifierProvider.value(
        value: state,
        child: const PlanETravelApp(),
      ),
    );
    expect(find.byType(MaterialApp), findsOneWidget);
    expect(state.isAuthenticated, isFalse);
  });

  test('ReservationModel.fromJson defaults missing status and paymentStatus safely', () {
    final model = ReservationModel.fromJson({
      'id': 'res-1',
      'reservation_code': 'OTA-TEST1234',
      'property_name': 'Azure Bay',
      'check_in_date': '2026-12-20',
      'check_out_date': '2026-12-22',
    });
    expect(model.status, equals('PENDING'));
    expect(model.paymentStatus, equals('UNPAID'));
    expect(model.currency, equals(''));
  });

  test('ApiService.resolveBaseUrl enforces non-empty HTTPS URL in release builds', () {
    expect(
      () => ApiService.resolveBaseUrl(releaseMode: true, configuredUrl: ''),
      throwsStateError,
    );
    expect(
      () => ApiService.resolveBaseUrl(releaseMode: true, configuredUrl: 'http://api.plane.travel/api/v1'),
      throwsStateError,
    );
    expect(
      ApiService.resolveBaseUrl(releaseMode: true, configuredUrl: 'https://api.plane.travel/api/v1/'),
      equals('https://api.plane.travel/api/v1'),
    );
  });

  test('ApiService sanitizes non-JSON errors, encodes path segments, and sends idempotency_key', () async {
    String? requestedPath;
    Map<String, dynamic>? sentBookingBody;
    var unauthorizedTriggered = false;

    final mockClient = MockClient((request) async {
      requestedPath = request.url.path;
      if (request.url.path.contains('/hotels/')) {
        return http.Response('<html><body>Internal Server Trace: secret</body></html>', 500);
      }
      if (request.url.path.endsWith('/bookings') && request.method == 'POST') {
        sentBookingBody = jsonDecode(request.body) as Map<String, dynamic>;
        return http.Response('{"detail": "Unauthorized"}', 401);
      }
      return http.Response('{"data": []}', 200);
    });

    final api = ApiService(
      client: mockClient,
      baseUrlOverride: 'https://api.plane.travel/api/v1',
      onUnauthorized: () => unauthorizedTriggered = true,
    );

    await expectLater(
      api.getHotelDetail('../admin/secret'),
      throwsA(predicate((e) => !e.toString().contains('Internal Server Trace'))),
    );
    expect(requestedPath, contains('..%2Fadmin%2Fsecret'));

    await expectLater(
      api.createReservation(
        propertyId: 'prop-1',
        checkInDate: '2026-12-20',
        checkOutDate: '2026-12-22',
        guestCount: 2,
        roomItems: [
          {'room_type_id': 'rt-1', 'rooms_count': 1}
        ],
      ),
      throwsException,
    );
    expect(unauthorizedTriggered, isTrue);
    expect(sentBookingBody?['idempotency_key'], isA<String>());
    expect((sentBookingBody?['idempotency_key'] as String).isNotEmpty, isTrue);
  });

  test('AppState.finalizeBooking rejects unauthenticated guest sessions', () async {
    final state = AppState(
      sessionStorage: InMemorySessionStorage(),
      autoFetchOnStart: false,
    );
    state.selectedProperty = PropertyDetailModel(
      id: 'prop-1',
      name: 'Sample Hotel',
      propertyType: 'HOTEL',
      city: 'Dhaka',
      country: 'Bangladesh',
      latitude: 23.7,
      longitude: 90.4,
      starRating: 4.5,
      reviewScore: 4.6,
      reviewCount: 10,
      coverImageUrl: '',
      galleryImages: const [],
      amenities: const [],
      cancellationPolicy: 'Standard',
      roomTypes: const [],
      associatedGuides: const [],
    );
    state.selectedRoom = RoomTypeModel(
      id: 'rt-1',
      name: 'Deluxe',
      description: 'Room',
      maxOccupancy: 2,
      bedConfiguration: 'King',
      basePricePerNight: 100.0,
      amenities: const [],
      images: const [],
    );

    expect(
      () => state.finalizeBooking(),
      throwsA(isA<AuthRequiredException>()),
    );
  });

  test('AppNetworkImage.sanitizeNetworkUrl rejects non-HTTP(S) schemes', () {
    expect(
      AppNetworkImage.sanitizeNetworkUrl('file:///etc/passwd'),
      equals(AppNetworkImage.defaultPropertyFallback),
    );
    expect(
      AppNetworkImage.sanitizeNetworkUrl('javascript:alert(1)'),
      equals(AppNetworkImage.defaultPropertyFallback),
    );
    expect(
      AppNetworkImage.sanitizeNetworkUrl('https://images.unsplash.com/photo-test.jpg'),
      equals('https://images.unsplash.com/photo-test.jpg'),
    );
  });
}
