import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';
import '../models/models.dart';
import 'api_http_client_stub.dart' if (dart.library.io) 'api_http_client_io.dart';

class ApiService {
  static const String envBaseUrl = String.fromEnvironment('API_BASE_URL');
  static const String envCertSha256 = String.fromEnvironment('API_CERT_SHA256');
  static final Uuid _uuid = Uuid();

  final http.Client _client;
  final String _baseUrlOverride;
  VoidCallback? onUnauthorized;
  String? _authToken;

  ApiService({
    http.Client? client,
    String? baseUrlOverride,
    this.onUnauthorized,
  })  : _client = client ?? createPlatformHttpClient(pinnedCertSha256: envCertSha256),
        _baseUrlOverride = (baseUrlOverride ?? '').trim();

  static String resolveBaseUrl({
    bool releaseMode = kReleaseMode,
    String configuredUrl = envBaseUrl,
    bool isWeb = kIsWeb,
    TargetPlatform? platform,
  }) {
    final trimmed = configuredUrl.trim();
    if (trimmed.isNotEmpty) {
      final uri = Uri.tryParse(trimmed);
      if (uri == null || uri.host.isEmpty) {
        throw StateError('Invalid API_BASE_URL configured.');
      }
      if (releaseMode && uri.scheme.toLowerCase() != 'https') {
        throw StateError('Release builds require an https:// API_BASE_URL.');
      }
      return trimmed.endsWith('/') ? trimmed.substring(0, trimmed.length - 1) : trimmed;
    }

    if (releaseMode) {
      throw StateError(
        'API_BASE_URL must be supplied via --dart-define=API_BASE_URL=https://... in release builds.',
      );
    }

    final targetPlatform = platform ?? defaultTargetPlatform;
    if (!isWeb && targetPlatform == TargetPlatform.android) {
      return 'http://10.0.2.2:8000/api/v1';
    }
    return 'http://127.0.0.1:8000/api/v1';
  }

  String get baseUrl =>
      _baseUrlOverride.isNotEmpty ? _baseUrlOverride : resolveBaseUrl();

  String? get authToken => _authToken;

  void setAuthToken(String? token) {
    _authToken = (token != null && token.trim().isNotEmpty) ? token.trim() : null;
  }

  Map<String, String> get _headers {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    };
    if (_authToken != null) {
      headers['Authorization'] = 'Bearer $_authToken';
    }
    return headers;
  }

  /// Parse JSON error payloads safely without exposing raw HTML/stack traces in Exceptions.
  static String extractSafeErrorMessage(
    int statusCode,
    String responseBody, {
    String fallback = 'Request failed. Please try again.',
  }) {
    try {
      final decoded = jsonDecode(responseBody);
      if (decoded is Map<String, dynamic>) {
        final detail = decoded['detail'] ?? decoded['message'];
        if (detail is String && detail.trim().isNotEmpty && detail.trim().length <= 240) {
          return detail.trim();
        }
        final errObj = decoded['error'];
        if (errObj is Map<String, dynamic> && errObj['message'] is String) {
          final msg = (errObj['message'] as String).trim();
          if (msg.isNotEmpty && msg.length <= 240) return msg;
        }
      }
    } on FormatException {
      // Non-JSON payload (e.g. HTML reverse proxy error page) must never be surfaced verbatim.
    }
    if (statusCode == 401) return 'Authentication required or session expired.';
    if (statusCode == 403) return 'You do not have permission to perform this action.';
    if (statusCode == 404) return 'Requested resource was not found.';
    if (statusCode == 429) return 'Too many requests. Please wait a moment and try again.';
    return fallback;
  }

  Never _throwHttpError(http.Response res, String fallback) {
    if (res.statusCode == 401) {
      _authToken = null;
      onUnauthorized?.call();
    }
    throw Exception(extractSafeErrorMessage(res.statusCode, res.body, fallback: fallback));
  }

  dynamic _decodeJsonOrThrow(http.Response res, String fallback) {
    try {
      return jsonDecode(res.body);
    } on FormatException {
      throw Exception(fallback);
    }
  }

  // --- Auth ---
  Future<Map<String, dynamic>> login(String email, String password) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/login'),
      headers: _headers,
      body: jsonEncode({'email': email.trim(), 'password': password}),
    );
    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Unexpected authentication response.');
      final data = json['data'] as Map<String, dynamic>;
      setAuthToken(data['access_token'] as String?);
      return data;
    }
    _throwHttpError(res, 'Login failed. Please check your credentials.');
  }

  Future<Map<String, dynamic>> register({
    required String fullName,
    required String email,
    required String password,
    String? phoneNumber,
  }) async {
    final payload = <String, dynamic>{
      'full_name': fullName.trim(),
      'email': email.trim(),
      'password': password,
    };
    if (phoneNumber != null && phoneNumber.trim().isNotEmpty) {
      payload['phone_number'] = phoneNumber.trim();
    }
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/register'),
      headers: _headers,
      body: jsonEncode(payload),
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Unexpected registration response.');
      return (json['data'] as Map<String, dynamic>?) ?? {};
    }
    _throwHttpError(res, 'Registration failed.');
  }

  Future<Map<String, dynamic>> sendOtp({
    required String target,
    String purpose = 'login',
  }) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/otp/send'),
      headers: _headers,
      body: jsonEncode({'target': target.trim(), 'purpose': purpose}),
    );
    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Unexpected OTP response.');
      return (json['data'] as Map<String, dynamic>?) ?? {};
    }
    _throwHttpError(res, 'Failed to send verification code.');
  }

  Future<Map<String, dynamic>> verifyOtp({
    required String target,
    required String otpCode,
    String purpose = 'login',
    String? newPassword,
  }) async {
    final payload = <String, dynamic>{
      'target': target.trim(),
      'otp_code': otpCode.trim(),
      'purpose': purpose,
    };
    if (newPassword != null && newPassword.isNotEmpty) {
      payload['new_password'] = newPassword;
    }
    final res = await _client.post(
      Uri.parse('$baseUrl/auth/otp/verify'),
      headers: _headers,
      body: jsonEncode(payload),
    );
    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Unexpected OTP verification response.');
      final data = json['data'] as Map<String, dynamic>;
      setAuthToken(data['access_token'] as String?);
      return data;
    }
    _throwHttpError(res, 'OTP verification failed.');
  }

  Future<UserModel> getMe() async {
    final res = await _client.get(Uri.parse('$baseUrl/auth/me'), headers: _headers);
    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Unexpected user profile response.');
      return UserModel.fromJson(json['data']);
    }
    _throwHttpError(res, 'Session expired.');
  }

  Future<void> logout() async {
    if (_authToken == null) return;
    try {
      await _client.post(Uri.parse('$baseUrl/auth/logout'), headers: _headers);
    } catch (_) {
      // Best-effort remote revocation; local session token is still cleared.
    } finally {
      _authToken = null;
    }
  }

  // --- Hotel Pipeline (Transactional) ---
  Future<List<HotelCardModel>> searchHotels({
    String? city,
    String? checkIn,
    String? checkOut,
    int guests = 1,
    double? minLat,
    double? maxLat,
    double? minLon,
    double? maxLon,
    String sortBy = 'recommended',
  }) async {
    final queryParams = <String, String>{
      'guests': guests.toString(),
      'sort_by': sortBy,
    };
    if (city != null && city.isNotEmpty) queryParams['city'] = city;
    if (checkIn != null) queryParams['check_in'] = checkIn;
    if (checkOut != null) queryParams['check_out'] = checkOut;
    if (minLat != null) queryParams['min_lat'] = minLat.toString();
    if (maxLat != null) queryParams['max_lat'] = maxLat.toString();
    if (minLon != null) queryParams['min_lon'] = minLon.toString();
    if (maxLon != null) queryParams['max_lon'] = maxLon.toString();

    final uri = Uri.parse('$baseUrl/hotels').replace(queryParameters: queryParams);
    final res = await _client.get(uri, headers: _headers);

    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse hotel search results.');
      final List items = json['data'] ?? [];
      return items.map((i) => HotelCardModel.fromJson(i)).toList();
    }
    _throwHttpError(res, 'Failed to search hotels.');
  }

  Future<PropertyDetailModel> getHotelDetail(String hotelId, {String? checkIn, String? checkOut}) async {
    final queryParams = <String, String>{};
    if (checkIn != null) queryParams['check_in'] = checkIn;
    if (checkOut != null) queryParams['check_out'] = checkOut;

    final safeHotelId = Uri.encodeComponent(hotelId);
    final uri = Uri.parse('$baseUrl/hotels/$safeHotelId').replace(queryParameters: queryParams);
    final res = await _client.get(uri, headers: _headers);

    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse hotel detail.');
      return PropertyDetailModel.fromJson(json['data']);
    }
    _throwHttpError(res, 'Failed to load hotel detail.');
  }

  // --- Resort Pipeline (Immersive + Guides) ---
  Future<List<ResortCardModel>> searchResorts({
    String? destination,
    String? checkIn,
    String? checkOut,
    int guests = 1,
    bool withGuidesOnly = false,
    String sortBy = 'featured',
  }) async {
    final queryParams = <String, String>{
      'guests': guests.toString(),
      'with_guides_only': withGuidesOnly.toString(),
      'sort_by': sortBy,
    };
    if (destination != null && destination.isNotEmpty) queryParams['destination'] = destination;
    if (checkIn != null) queryParams['check_in'] = checkIn;
    if (checkOut != null) queryParams['check_out'] = checkOut;

    final uri = Uri.parse('$baseUrl/resorts').replace(queryParameters: queryParams);
    final res = await _client.get(uri, headers: _headers);

    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse resort search results.');
      final List items = json['data'] ?? [];
      return items.map((i) => ResortCardModel.fromJson(i)).toList();
    }
    _throwHttpError(res, 'Failed to search resorts.');
  }

  Future<PropertyDetailModel> getResortDetail(String resortId, {String? checkIn, String? checkOut}) async {
    final queryParams = <String, String>{};
    if (checkIn != null) queryParams['check_in'] = checkIn;
    if (checkOut != null) queryParams['check_out'] = checkOut;

    final safeResortId = Uri.encodeComponent(resortId);
    final uri = Uri.parse('$baseUrl/resorts/$safeResortId').replace(queryParameters: queryParams);
    final res = await _client.get(uri, headers: _headers);

    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse resort detail.');
      return PropertyDetailModel.fromJson(json['data']);
    }
    _throwHttpError(res, 'Failed to load resort detail.');
  }

  // --- Local Guide Profile ---
  Future<LocalGuideModel> getGuideDetail(String guideId) async {
    final safeGuideId = Uri.encodeComponent(guideId);
    final uri = Uri.parse('$baseUrl/guides/$safeGuideId');
    final res = await _client.get(uri, headers: _headers);
    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse guide detail.');
      return LocalGuideModel.fromJson(json['data']);
    }
    _throwHttpError(res, 'Failed to load guide details.');
  }

  // --- Booking & Quote Engine ---
  Future<PriceQuoteModel> getPriceQuote({
    required String propertyId,
    required String checkInDate,
    required String checkOutDate,
    required List<Map<String, dynamic>> roomItems,
    Map<String, dynamic>? guideBundle,
  }) async {
    final body = {
      'property_id': propertyId,
      'check_in_date': checkInDate,
      'check_out_date': checkOutDate,
      'room_items': roomItems,
      if (guideBundle != null) 'guide_bundle': guideBundle,
    };

    final res = await _client.post(
      Uri.parse('$baseUrl/bookings/quote'),
      headers: _headers,
      body: jsonEncode(body),
    );

    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse price quote.');
      return PriceQuoteModel.fromJson(json['data']);
    }
    _throwHttpError(res, 'Failed to compute price quote.');
  }

  Future<ReservationModel> createReservation({
    required String propertyId,
    required String checkInDate,
    required String checkOutDate,
    required int guestCount,
    required List<Map<String, dynamic>> roomItems,
    Map<String, dynamic>? guideBundle,
    String? specialRequests,
    String? idempotencyKey,
  }) async {
    final resolvedKey = (idempotencyKey != null && idempotencyKey.trim().isNotEmpty)
        ? idempotencyKey.trim()
        : 'mob_${_uuid.v4()}';
    final body = {
      'property_id': propertyId,
      'check_in_date': checkInDate,
      'check_out_date': checkOutDate,
      'guest_count': guestCount,
      'room_items': roomItems,
      'idempotency_key': resolvedKey,
      if (guideBundle != null) 'guide_bundle': guideBundle,
      if (specialRequests != null) 'special_requests': specialRequests,
    };

    final res = await _client.post(
      Uri.parse('$baseUrl/bookings'),
      headers: _headers,
      body: jsonEncode(body),
    );

    if (res.statusCode == 201) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse booking response.');
      return ReservationModel.fromJson(json['data']);
    }
    _throwHttpError(res, 'Booking transaction failed.');
  }

  Future<List<ReservationModel>> getMyReservations() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/bookings/my-reservations'),
      headers: _headers,
    );
    if (res.statusCode == 200) {
      final json = _decodeJsonOrThrow(res, 'Failed to parse reservations.');
      final List items = json['data'] ?? [];
      return items.map((i) => ReservationModel.fromJson(i)).toList();
    }
    _throwHttpError(res, 'Failed to load user reservations.');
  }
}
