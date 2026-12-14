import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/models.dart';
import '../services/api_service.dart';
import '../services/session_storage.dart';

enum JourneyType { hotel, resort }

class AuthRequiredException implements Exception {
  final String message;
  AuthRequiredException([this.message = 'Please sign in to continue.']);

  @override
  String toString() => message;
}

class AppState extends ChangeNotifier {
  final ApiService api;
  final SessionStorage _storage;

  AppState({
    ApiService? apiService,
    SessionStorage? sessionStorage,
    bool autoFetchOnStart = true,
  })  : api = apiService ?? ApiService(),
        _storage = sessionStorage ?? SecureSessionStorage() {
    this.api.onUnauthorized = _handleUnauthorizedSession;
    restoreSession();
    if (autoFetchOnStart) {
      fetchHotels();
      fetchResorts();
    }
  }


  // Theme State (default dark mode matching consumer portal)
  ThemeMode currentTheme = ThemeMode.dark;

  void toggleTheme() {
    currentTheme = currentTheme == ThemeMode.light ? ThemeMode.dark : ThemeMode.light;
    notifyListeners();
  }

  // Authentication

  UserModel? currentUser;
  bool isAuthenticated = false;

  // Dual-Journey Tab State
  JourneyType activeJourney = JourneyType.hotel;

  // Hotel Screen Map/List View Persistence
  bool isHotelMapView = false;

  void toggleHotelMapView() {
    isHotelMapView = !isHotelMapView;
    notifyListeners();
  }

  void setHotelMapView(bool value) {
    if (isHotelMapView != value) {
      isHotelMapView = value;
      notifyListeners();
    }
  }

  // Resort Screen Map/List View Persistence
  bool isResortMapView = false;

  void toggleResortMapView() {
    isResortMapView = !isResortMapView;
    notifyListeners();
  }

  void setResortMapView(bool value) {
    if (isResortMapView != value) {
      isResortMapView = value;
      notifyListeners();
    }
  }

  // Date Selection Defaults (Check-in tomorrow, Check-out 3 days later)
  DateTime checkInDate = DateTime.now().add(const Duration(days: 1));
  DateTime checkOutDate = DateTime.now().add(const Duration(days: 4));
  int guestCount = 2;

  // Search Results & Loading
  bool isLoading = false;
  String? errorMessage;

  List<HotelCardModel> hotelResults = [];
  List<ResortCardModel> resortResults = [];

  // Active Draft Booking Flow
  PropertyDetailModel? selectedProperty;
  RoomTypeModel? selectedRoom;
  int selectedRoomCount = 1;
  LocalGuideModel? selectedGuideBundle; // The Local Guide Bundling feature state
  String? guideSpecialRequests;

  PriceQuoteModel? currentPriceQuote;
  bool isCalculatingQuote = false;

  String get formattedCheckIn => DateFormat('yyyy-MM-dd').format(checkInDate);
  String get formattedCheckOut => DateFormat('yyyy-MM-dd').format(checkOutDate);
  String get displayDateRange =>
      "${DateFormat('MMM d').format(checkInDate)} - ${DateFormat('MMM d, yyyy').format(checkOutDate)}";

  void setJourney(JourneyType journey) {
    activeJourney = journey;
    notifyListeners();
  }

  void setDates(DateTime checkIn, DateTime checkOut) {
    checkInDate = checkIn;
    checkOutDate = checkOut;
    notifyListeners();
    // Refresh search results for new dates
    if (activeJourney == JourneyType.hotel) {
      fetchHotels();
    } else {
      fetchResorts();
    }
  }

  void _handleUnauthorizedSession() {
    currentUser = null;
    isAuthenticated = false;
    _storage.clear();
    notifyListeners();
  }

  Future<void> _persistSession(Map<String, dynamic> authData) async {
    final token = authData['access_token'] as String?;
    final userMap = authData['user'] as Map<String, dynamic>?;
    if (token != null && token.isNotEmpty) {
      api.setAuthToken(token);
      await _storage.writeToken(token);
    }
    if (userMap != null) {
      currentUser = UserModel.fromJson(userMap);
      isAuthenticated = true;
      await _storage.writeUserJson(jsonEncode(userMap));
    }
    notifyListeners();
  }

  Future<void> restoreSession() async {
    final savedToken = await _storage.readToken();
    if (savedToken == null || savedToken.trim().isEmpty) {
      return;
    }
    api.setAuthToken(savedToken);
    try {
      final me = await api.getMe();
      currentUser = me;
      isAuthenticated = true;
      notifyListeners();
    } catch (_) {
      api.setAuthToken(null);
      await _storage.clear();
      currentUser = null;
      isAuthenticated = false;
      notifyListeners();
    }
  }

  Future<void> login(String email, String password) async {
    final res = await api.login(email, password);
    await _persistSession(res);
  }

  Future<void> register({
    required String fullName,
    required String email,
    required String password,
    String? phoneNumber,
  }) async {
    await api.register(
      fullName: fullName,
      email: email,
      password: password,
      phoneNumber: phoneNumber,
    );
    await login(email, password);
  }

  Future<void> sendOtp({
    required String target,
    String purpose = 'login',
  }) async {
    await api.sendOtp(target: target, purpose: purpose);
  }

  Future<void> verifyOtp({
    required String target,
    required String otpCode,
    String purpose = 'login',
    String? newPassword,
  }) async {
    final res = await api.verifyOtp(
      target: target,
      otpCode: otpCode,
      purpose: purpose,
      newPassword: newPassword,
    );
    await _persistSession(res);
  }

  Future<void> logout() async {
    await api.logout();
    await _storage.clear();
    currentUser = null;
    isAuthenticated = false;
    notifyListeners();
  }

  // --- Hotel Pipeline Search ---
  Future<void> fetchHotels({String? city, String sortBy = 'recommended'}) async {
    isLoading = true;
    errorMessage = null;
    notifyListeners();

    try {
      hotelResults = await api.searchHotels(
        city: city,
        checkIn: formattedCheckIn,
        checkOut: formattedCheckOut,
        guests: guestCount,
        sortBy: sortBy,
      );
    } catch (e) {
      errorMessage = e.toString();
    } finally {
      isLoading = false;
      notifyListeners();
    }
  }

  // --- Resort Pipeline Search ---
  Future<void> fetchResorts({String? destination, bool withGuidesOnly = false, String sortBy = 'featured'}) async {
    isLoading = true;
    errorMessage = null;
    notifyListeners();

    try {
      resortResults = await api.searchResorts(
        destination: destination,
        checkIn: formattedCheckIn,
        checkOut: formattedCheckOut,
        guests: guestCount,
        withGuidesOnly: withGuidesOnly,
        sortBy: sortBy,
      );
    } catch (e) {
      errorMessage = e.toString();
    } finally {
      isLoading = false;
      notifyListeners();
    }
  }

  // --- Guide Bundling & Cart Actions ---
  void selectProperty(PropertyDetailModel property) {
    selectedProperty = property;
    selectedRoom = property.roomTypes.isNotEmpty ? property.roomTypes.first : null;
    selectedGuideBundle = null;
    currentPriceQuote = null;
    notifyListeners();
    calculateQuote();
  }

  void selectRoom(RoomTypeModel room) {
    selectedRoom = room;
    notifyListeners();
    calculateQuote();
  }

  void toggleGuideBundle(LocalGuideModel guide) {
    if (selectedGuideBundle?.id == guide.id) {
      selectedGuideBundle = null; // Unbundle
    } else {
      selectedGuideBundle = guide; // Bundle selected guide
    }
    notifyListeners();
    calculateQuote();
  }

  void clearGuideBundle() {
    selectedGuideBundle = null;
    notifyListeners();
    calculateQuote();
  }

  Future<void> calculateQuote() async {
    if (selectedProperty == null || selectedRoom == null) return;

    isCalculatingQuote = true;
    notifyListeners();

    try {
      final roomItems = [
        {'room_type_id': selectedRoom!.id, 'rooms_count': selectedRoomCount}
      ];

      Map<String, dynamic>? guideItem;
      if (selectedGuideBundle != null) {
        guideItem = {
          'guide_id': selectedGuideBundle!.id,
          'service_date': formattedCheckIn,
          'duration_days': 1,
          'special_requirements': guideSpecialRequests ?? 'Exclusive resort excursion',
        };
      }

      currentPriceQuote = await api.getPriceQuote(
        propertyId: selectedProperty!.id,
        checkInDate: formattedCheckIn,
        checkOutDate: formattedCheckOut,
        roomItems: roomItems,
        guideBundle: guideItem,
      );
    } catch (e) {
      errorMessage = e.toString();
    } finally {
      isCalculatingQuote = false;
      notifyListeners();
    }
  }

  Future<ReservationModel> finalizeBooking() async {
    if (selectedProperty == null || selectedRoom == null) {
      throw Exception('Missing property or room selection');
    }

    if (!isAuthenticated) {
      throw AuthRequiredException('Please sign in to complete your reservation.');
    }

    final roomItems = [
      {'room_type_id': selectedRoom!.id, 'rooms_count': selectedRoomCount}
    ];

    Map<String, dynamic>? guideItem;
    if (selectedGuideBundle != null) {
      guideItem = {
        'guide_id': selectedGuideBundle!.id,
        'service_date': formattedCheckIn,
        'duration_days': 1,
        'special_requirements': guideSpecialRequests ?? 'Exclusive resort excursion',
      };
    }

    final reservation = await api.createReservation(
      propertyId: selectedProperty!.id,
      checkInDate: formattedCheckIn,
      checkOutDate: formattedCheckOut,
      guestCount: guestCount,
      roomItems: roomItems,
      guideBundle: guideItem,
      specialRequests: "Special booking via Plan-E Mobile App.",
    );

    return reservation;
  }
}
