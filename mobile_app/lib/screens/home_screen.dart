import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../providers/app_state.dart';
import '../theme/app_theme.dart';
import 'hotel_search_screen.dart';
import 'resort_search_screen.dart';
import 'my_trips_screen.dart';
import '../widgets/auth_bottom_sheet.dart';
import '../widgets/app_logo.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int currentNavIndex = 0;

  @override
  Widget build(BuildContext context) {
    final state = Provider.of<AppState>(context);

    return Scaffold(
      appBar: AppBar(
        backgroundColor: AppTheme.getCardColor(context),
        elevation: 0,
        titleSpacing: 16,
        shape: Border(
          bottom: BorderSide(color: AppTheme.getBorderColor(context), width: 1),
        ),
        title: const PlanELogo(
          iconSize: 28,
          fontSize: 20,
        ),
        actions: [
          Container(
            width: 36,
            height: 36,
            margin: const EdgeInsets.only(right: 8),
            decoration: BoxDecoration(
              color: AppTheme.getSurfaceColor(context),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AppTheme.getInputBorderColor(context)),
            ),
            child: IconButton(
              padding: EdgeInsets.zero,
              icon: Icon(
                state.currentTheme == ThemeMode.dark ? Icons.light_mode : Icons.dark_mode,
                color: AppTheme.brandColor,
                size: 18,
              ),
              onPressed: () {
                state.toggleTheme();
              },
            ),
          ),
          Container(
            width: 36,
            height: 36,
            margin: const EdgeInsets.only(right: 16),
            decoration: BoxDecoration(
              color: AppTheme.getSurfaceColor(context),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AppTheme.getInputBorderColor(context)),
            ),
            child: IconButton(
              padding: EdgeInsets.zero,
              icon: Icon(
                state.isAuthenticated ? Icons.account_circle : Icons.account_circle_outlined,
                color: AppTheme.brandColor,
                size: 18,
              ),
              onPressed: () {
                if (!state.isAuthenticated) {
                  AuthBottomSheet.show(context);
                } else {
                  setState(() {
                    currentNavIndex = 2;
                  });
                }
              },
            ),
          ),
        ],
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(60),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            decoration: BoxDecoration(
              color: AppTheme.getCardColor(context),
            ),
            child: _buildDualJourneySegmentedControl(state),
          ),
        ),
      ),
      body: currentNavIndex == 0
          ? (state.activeJourney == JourneyType.hotel
              ? const HotelSearchScreen()
              : const ResortSearchScreen())
          : currentNavIndex == 1
              ? MyTripsScreen(onExploreTap: () => setState(() => currentNavIndex = 0))
              : _buildProfileTab(context, state),
      bottomNavigationBar: Container(
        decoration: BoxDecoration(
          color: AppTheme.getCardColor(context),
          border: Border(top: BorderSide(color: AppTheme.getBorderColor(context), width: 1)),
        ),
        child: BottomNavigationBar(
          elevation: 0,
          backgroundColor: AppTheme.getCardColor(context),
          currentIndex: currentNavIndex,
          selectedItemColor: AppTheme.brandColor,
          unselectedItemColor: AppTheme.textMuted,
          selectedLabelStyle: const TextStyle(fontWeight: FontWeight.bold, fontSize: 10),
          unselectedLabelStyle: const TextStyle(fontWeight: FontWeight.w500, fontSize: 10),
          type: BottomNavigationBarType.fixed,
          onTap: (index) {
            setState(() {
              currentNavIndex = index;
            });
          },
          items: const [
            BottomNavigationBarItem(icon: Icon(Icons.explore), label: "Explore"),
            BottomNavigationBarItem(icon: Icon(Icons.bookmark_outline), label: "My Trips"),
            BottomNavigationBarItem(icon: Icon(Icons.person_outline), label: "Profile"),
          ],
        ),
      ),
    );
  }

  Widget _buildProfileTab(BuildContext context, AppState state) {
    final user = state.currentUser;
    if (!state.isAuthenticated || user == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.lock_person_outlined, size: 64, color: AppTheme.textMuted),
              const SizedBox(height: 16),
              Text(
                'Sign in to your traveler profile',
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w800,
                  color: AppTheme.getTextColor(context),
                ),
              ),
              const SizedBox(height: 8),
              Text(
                'Manage reservations, secure saved tokens, and sign out from any device.',
                textAlign: TextAlign.center,
                style: TextStyle(color: AppTheme.getSecondaryTextColor(context)),
              ),
              const SizedBox(height: 20),
              ElevatedButton(
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppTheme.brandColor,
                  foregroundColor: Colors.black,
                ),
                onPressed: () => AuthBottomSheet.show(context),
                child: const Text('Sign In / Register', style: TextStyle(fontWeight: FontWeight.bold)),
              ),
            ],
          ),
        ),
      );
    }

    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: AppTheme.getCardColor(context),
              borderRadius: BorderRadius.circular(16),
              border: Border.all(color: AppTheme.getBorderColor(context)),
            ),
            child: Row(
              children: [
                const CircleAvatar(
                  radius: 26,
                  child: Icon(Icons.person, size: 28),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        user.fullName,
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w800,
                          color: AppTheme.getTextColor(context),
                        ),
                      ),
                      Text(
                        user.email,
                        style: TextStyle(fontSize: 13, color: AppTheme.getSecondaryTextColor(context)),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 24),
          SizedBox(
            width: double.infinity,
            height: 48,
            child: OutlinedButton.icon(
              icon: const Icon(Icons.logout, color: AppTheme.error),
              label: const Text(
                'Sign Out',
                style: TextStyle(color: AppTheme.error, fontWeight: FontWeight.w700),
              ),
              onPressed: () async {
                await state.logout();
                if (context.mounted) {
                  ScaffoldMessenger.of(context).showSnackBar(
                    const SnackBar(content: Text('Signed out and session token revoked.')),
                  );
                }
              },
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDualJourneySegmentedControl(AppState state) {
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: AppTheme.getSegmentedBgColor(context),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppTheme.getBorderColor(context)),
      ),
      child: Row(
        children: [
          // 1. Hotel Journey Tab (Fast, Transactional)
          Expanded(
            child: GestureDetector(
              onTap: () => state.setJourney(JourneyType.hotel),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 200),
                padding: const EdgeInsets.symmetric(vertical: 10),
                decoration: BoxDecoration(
                  color: state.activeJourney == JourneyType.hotel
                      ? AppTheme.hotelAccent
                      : Colors.transparent,
                  borderRadius: BorderRadius.circular(10),
                  boxShadow: state.activeJourney == JourneyType.hotel
                      ? [BoxShadow(color: AppTheme.hotelAccent.withValues(alpha: 0.3), blurRadius: 8, offset: const Offset(0, 2))]
                      : null,
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(
                      Icons.apartment,
                      size: 16,
                      color: state.activeJourney == JourneyType.hotel ? AppTheme.blackColor : AppTheme.getSecondaryTextColor(context),
                    ),
                    const SizedBox(width: 6),
                    Text(
                      "HOTELS",
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                        color: state.activeJourney == JourneyType.hotel ? AppTheme.blackColor : AppTheme.getSecondaryTextColor(context),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(width: 4),

          // 2. Resort Journey Tab (Immersive Vacation + Guides)
          Expanded(
            child: GestureDetector(
              onTap: () => state.setJourney(JourneyType.resort),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 200),
                padding: const EdgeInsets.symmetric(vertical: 10),
                decoration: BoxDecoration(
                  color: state.activeJourney == JourneyType.resort
                      ? AppTheme.resortAccent
                      : Colors.transparent,
                  borderRadius: BorderRadius.circular(10),
                  boxShadow: state.activeJourney == JourneyType.resort
                      ? [BoxShadow(color: AppTheme.resortAccent.withValues(alpha: 0.3), blurRadius: 8, offset: const Offset(0, 2))]
                      : null,
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(
                      Icons.beach_access,
                      size: 16,
                      color: state.activeJourney == JourneyType.resort ? AppTheme.blackColor : AppTheme.getSecondaryTextColor(context),
                    ),
                    const SizedBox(width: 6),
                    Text(
                      "RESORTS",
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                        color: state.activeJourney == JourneyType.resort ? AppTheme.blackColor : AppTheme.getSecondaryTextColor(context),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
