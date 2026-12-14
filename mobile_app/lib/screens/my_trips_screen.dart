import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../providers/app_state.dart';
import '../models/models.dart';
import '../theme/app_theme.dart';
import '../widgets/auth_bottom_sheet.dart';

class MyTripsScreen extends StatefulWidget {
  final VoidCallback? onExploreTap;

  const MyTripsScreen({super.key, this.onExploreTap});

  @override
  State<MyTripsScreen> createState() => _MyTripsScreenState();
}

class _MyTripsScreenState extends State<MyTripsScreen> {
  List<ReservationModel> reservations = [];
  bool isLoading = false;
  String? errorMessage;

  @override
  void initState() {
    super.initState();
    _loadTrips();
  }

  Future<void> _loadTrips() async {
    final state = Provider.of<AppState>(context, listen: false);
    if (!state.isAuthenticated) {
      if (mounted) {
        setState(() {
          reservations = [];
          isLoading = false;
          errorMessage = null;
        });
      }
      return;
    }
    setState(() {
      isLoading = true;
      errorMessage = null;
    });
    try {
      final items = await state.api.getMyReservations();
      if (mounted) {
        setState(() {
          reservations = items;
          isLoading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          errorMessage = e.toString().replaceFirst('Exception: ', '');
          isLoading = false;
        });
      }
    }
  }

  Color _statusColor(String status) {
    final s = status.toUpperCase();
    if (s == 'CONFIRMED' || s == 'COMPLETED' || s == 'PAID') return AppTheme.success;
    if (s == 'CANCELLED' || s == 'FAILED' || s == 'REFUNDED') return AppTheme.error;
    return AppTheme.guideGold;
  }

  @override
  Widget build(BuildContext context) {
    final state = Provider.of<AppState>(context);

    return Scaffold(
      appBar: AppBar(
        title: const Text('My Reservations'),
        actions: [
          if (state.isAuthenticated)
            IconButton(
              icon: const Icon(Icons.refresh),
              onPressed: _loadTrips,
            ),
        ],
      ),
      body: !state.isAuthenticated
          ? _buildSignInRequiredState(context)
          : isLoading
              ? const Center(child: CircularProgressIndicator())
              : errorMessage != null
                  ? Center(
                      child: Padding(
                        padding: const EdgeInsets.all(24),
                        child: Text(errorMessage!, textAlign: TextAlign.center),
                      ),
                    )
                  : reservations.isEmpty
                      ? _buildEmptyState()
                      : ListView.builder(
                          padding: const EdgeInsets.all(16),
                          itemCount: reservations.length,
                          itemBuilder: (context, idx) {
                            final res = reservations[idx];
                            final isResort = res.bookingType.contains('RESORT');
                            final hasGuide = res.guideName != null;
                            final statusColor = _statusColor(res.status);
                            final isPaid = res.paymentStatus.toUpperCase() == 'PAID';

                            return Container(
                              margin: const EdgeInsets.only(bottom: 16),
                              padding: const EdgeInsets.all(16),
                              decoration: BoxDecoration(
                                color: AppTheme.getCardColor(context),
                                borderRadius: BorderRadius.circular(16),
                                border: Border.all(color: AppTheme.getBorderColor(context)),
                                boxShadow: [
                                  BoxShadow(
                                    color: Colors.black.withOpacity(0.04),
                                    blurRadius: 10,
                                    offset: const Offset(0, 4),
                                  ),
                                ],
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                    children: [
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                        decoration: BoxDecoration(
                                          color: isResort ? AppTheme.resortLight : AppTheme.hotelLight,
                                          borderRadius: BorderRadius.circular(6),
                                        ),
                                        child: Text(
                                          isResort ? 'RESORT STAY' : 'CITY HOTEL',
                                          style: TextStyle(
                                            fontSize: 10,
                                            fontWeight: FontWeight.w800,
                                            color: isResort ? AppTheme.resortAccent : AppTheme.hotelAccent,
                                          ),
                                        ),
                                      ),
                                      Text(
                                        res.reservationCode,
                                        style: TextStyle(
                                          fontWeight: FontWeight.w800,
                                          fontSize: 13,
                                          color: AppTheme.getTextColor(context),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 10),
                                  Text(
                                    res.propertyName,
                                    style: TextStyle(
                                      fontWeight: FontWeight.w800,
                                      fontSize: 16,
                                      color: AppTheme.getTextColor(context),
                                    ),
                                  ),
                                  const SizedBox(height: 4),
                                  Text(
                                    '${res.checkInDate} → ${res.checkOutDate} (${res.totalNights} nights)',
                                    style: TextStyle(
                                      fontSize: 12,
                                      color: AppTheme.getSecondaryTextColor(context),
                                    ),
                                  ),
                                  if (hasGuide) ...[
                                    const SizedBox(height: 10),
                                    Container(
                                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                                      decoration: BoxDecoration(
                                        color: AppTheme.guideLight.withOpacity(0.6),
                                        borderRadius: BorderRadius.circular(8),
                                      ),
                                      child: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          const Icon(Icons.verified, size: 14, color: AppTheme.guideGold),
                                          const SizedBox(width: 6),
                                          Text(
                                            'Bundled Guide: ${res.guideName}',
                                            style: const TextStyle(
                                              fontSize: 11,
                                              fontWeight: FontWeight.w700,
                                              color: AppTheme.guideGold,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ],
                                  const Divider(height: 24),
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                    children: [
                                      Text(
                                        '${isPaid ? 'Paid' : 'Total (${res.paymentStatus})'}: ${formatCurrency(res.totalAmount, res.currency)}',
                                        style: TextStyle(
                                          fontWeight: FontWeight.w700,
                                          color: AppTheme.getTextColor(context),
                                        ),
                                      ),
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                        decoration: BoxDecoration(
                                          color: statusColor.withOpacity(0.12),
                                          borderRadius: BorderRadius.circular(6),
                                        ),
                                        child: Text(
                                          res.status,
                                          style: TextStyle(
                                            color: statusColor,
                                            fontSize: 10,
                                            fontWeight: FontWeight.w800,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                ],
                              ),
                            );
                          },
                        ),
    );
  }

  Widget _buildSignInRequiredState(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const Icon(Icons.lock_outline, size: 64, color: AppTheme.textMuted),
            const SizedBox(height: 20),
            Text(
              'Sign in to view your trips',
              style: TextStyle(
                fontSize: 20,
                fontWeight: FontWeight.w900,
                color: AppTheme.getTextColor(context),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              'Authenticate with your Plan-E traveler account to inspect reservations and booking codes.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 14, color: AppTheme.getSecondaryTextColor(context)),
            ),
            const SizedBox(height: 24),
            ElevatedButton(
              style: ElevatedButton.styleFrom(
                backgroundColor: AppTheme.brandColor,
                foregroundColor: Colors.black,
                padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 14),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              ),
              onPressed: () async {
                final loggedIn = await AuthBottomSheet.show(context);
                if (loggedIn) {
                  await _loadTrips();
                }
              },
              child: const Text('Sign In', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildEmptyState() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Container(
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: AppTheme.getSurfaceColor(context),
              shape: BoxShape.circle,
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withOpacity(0.05),
                  blurRadius: 10,
                  spreadRadius: 2,
                )
              ],
            ),
            child: const Icon(Icons.luggage_outlined, size: 64, color: AppTheme.textMuted),
          ),
          const SizedBox(height: 24),
          Text(
            'No trips yet',
            style: TextStyle(fontSize: 22, fontWeight: FontWeight.w900, color: AppTheme.getTextColor(context)),
          ),
          const SizedBox(height: 8),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 40),
            child: Text(
              'Time to dust off your bags and start planning your next sanctuary escape.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 14, color: AppTheme.getSecondaryTextColor(context), height: 1.4),
            ),
          ),
          const SizedBox(height: 32),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: AppTheme.brandColor,
              foregroundColor: AppTheme.blackColor,
              padding: const EdgeInsets.symmetric(horizontal: 32, vertical: 16),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
            ),
            onPressed: () {
              if (widget.onExploreTap != null) {
                widget.onExploreTap!();
              } else if (Navigator.canPop(context)) {
                Navigator.pop(context);
              }
            },
            child: const Text('Start Exploring', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
          ),
        ],
      ),
    );
  }
}
