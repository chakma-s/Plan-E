import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../models/models.dart';
import '../theme/app_theme.dart';
import 'home_screen.dart';

class BookingSuccessScreen extends StatelessWidget {
  final ReservationModel reservation;

  const BookingSuccessScreen({super.key, required this.reservation});

  @override
  Widget build(BuildContext context) {
    final hasGuide = reservation.guideName != null;
    final isConfirmed = reservation.status.toUpperCase() == 'CONFIRMED';
    final isPaid = reservation.paymentStatus.toUpperCase() == 'PAID';

    return Scaffold(
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: Column(
            children: [
              const SizedBox(height: 20),
              // Status Badge
              Container(
                padding: const EdgeInsets.all(20),
                decoration: BoxDecoration(
                  color: (isConfirmed ? AppTheme.success : AppTheme.guideGold).withOpacity(0.12),
                  shape: BoxShape.circle,
                ),
                child: Icon(
                  isConfirmed ? Icons.check_circle : Icons.schedule,
                  color: isConfirmed ? AppTheme.success : AppTheme.guideGold,
                  size: 64,
                ),
              ),
              const SizedBox(height: 16),
              Text(
                isConfirmed ? "Reservation Confirmed!" : "Reservation ${reservation.status}",
                style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w900, color: AppTheme.textPrimary),
              ),
              const SizedBox(height: 6),
              Text(
                isConfirmed
                    ? "Your room allocation has been atomically secured."
                    : "Your inventory hold is reserved (Payment status: ${reservation.paymentStatus}).",
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 13, color: AppTheme.textSecondary),
              ),
              const SizedBox(height: 24),

              // Reservation Code Card
              Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: AppTheme.surface,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: AppTheme.divider),
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Text("RESERVATION CODE", style: TextStyle(fontSize: 10, color: AppTheme.textMuted, fontWeight: FontWeight.w700)),
                        const SizedBox(height: 4),
                        Text(
                          reservation.reservationCode,
                          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900, letterSpacing: 1.2),
                        ),
                      ],
                    ),
                    IconButton(
                      icon: const Icon(Icons.copy, size: 20, color: AppTheme.textSecondary),
                      onPressed: () {
                        Clipboard.setData(ClipboardData(text: reservation.reservationCode));
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text("Reservation code copied to clipboard!")),
                        );
                      },
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 20),

              // Stay Details Card
              Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: AppTheme.getCardColor(context),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: AppTheme.getBorderColor(context)),
                ),
                child: Column(
                  children: [
                    _buildRow(context, "Property", reservation.propertyName),
                    const Divider(height: 20),
                    _buildRow(context, "Dates", "${reservation.checkInDate} → ${reservation.checkOutDate}"),
                    const Divider(height: 20),
                    _buildRow(context, "Status", "${reservation.status} (${reservation.paymentStatus})"),
                    const Divider(height: 20),
                    _buildRow(
                      context,
                      isPaid ? "Total Paid" : "Amount Due",
                      formatCurrency(reservation.totalAmount, reservation.currency),
                    ),
                  ],
                ),
              ),

              // Bundled Local Guide Confirmation (if applicable)
              if (hasGuide) ...[
                const SizedBox(height: 16),
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: AppTheme.guideLight.withOpacity(0.5),
                    borderRadius: BorderRadius.circular(16),
                    border: Border.all(color: AppTheme.guideGold.withOpacity(0.5)),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.verified, color: AppTheme.guideGold, size: 28),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text(
                              "BUNDLED LOCAL GUIDE",
                              style: TextStyle(fontSize: 10, fontWeight: FontWeight.w800, color: AppTheme.guideGold),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              reservation.guideName!,
                              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14, color: AppTheme.getTextColor(context)),
                            ),
                            Text(
                              "Your guide will meet you at resort check-in.",
                              style: TextStyle(fontSize: 11, color: AppTheme.getSecondaryTextColor(context)),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ],
              const SizedBox(height: 36),

              // Return to Home
              SizedBox(
                width: double.infinity,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppTheme.brandColor,
                    foregroundColor: Colors.black,
                  ),
                  onPressed: () {
                    Navigator.pushAndRemoveUntil(
                      context,
                      MaterialPageRoute(builder: (ctx) => const HomeScreen()),
                      (route) => false,
                    );
                  },
                  child: const Text("Return to Home Explorer", style: TextStyle(fontWeight: FontWeight.w800, color: Colors.black)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildRow(BuildContext context, String label, String value) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Text(label, style: TextStyle(fontSize: 13, color: AppTheme.getSecondaryTextColor(context))),
        Text(value, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: AppTheme.getTextColor(context))),
      ],
    );
  }
}
