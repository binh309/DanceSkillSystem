const { PrismaClient, UserRole, UserStatus } = require('@prisma/client');

const prisma = new PrismaClient();

const developmentUsers = [
    {
        phonenumber: 'SYSTEM_BOT',
        password: 'SYSTEM_BOT_NO_LOGIN',
        username: 'System Bot',
        role: UserRole.GV,
    },
    {
        phonenumber: '0900000001',
        password: 'Dance123',
        username: 'Demo Teacher',
        role: UserRole.GV,
    },
    {
        phonenumber: '0900000002',
        password: 'Dance123',
        username: 'Demo Student',
        role: UserRole.HV,
    },
];

async function main() {
    for (const user of developmentUsers) {
        await prisma.user.upsert({
            where: { phonenumber: user.phonenumber },
            update: {
                username: user.username,
                role: user.role,
                status: UserStatus.ACTIVE,
            },
            create: {
                ...user,
                status: UserStatus.ACTIVE,
            },
        });
    }
}

main()
    .then(() => {
        console.log('Seeded SystemBot, demo teacher, and demo student.');
    })
    .catch((error) => {
        console.error(error);
        process.exitCode = 1;
    })
    .finally(async () => {
        await prisma.$disconnect();
    });

