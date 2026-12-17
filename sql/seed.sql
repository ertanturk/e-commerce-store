USE [Project-Main];
GO

SET XACT_ABORT ON;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @home_category_id BIGINT;
    DECLARE @decor_category_id BIGINT;
    DECLARE @vase_product_id BIGINT;
    DECLARE @mirror_product_id BIGINT;
    DECLARE @lamp_product_id BIGINT;
    DECLARE @vase_variant_id BIGINT;
    DECLARE @mirror_variant_id BIGINT;
    DECLARE @lamp_variant_id BIGINT;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[Category] WHERE slug = 'seed-home-living'
    )
    BEGIN
        INSERT INTO [Catalog].[Category]
            (parent_id, name, slug, description, is_active)
        VALUES
            (NULL, N'Ev & Yaşam', 'seed-home-living',
             N'Evde kullanıma yönelik el yapımı ve dekoratif ürünler.', 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[Category] WHERE slug = 'seed-decorative-objects'
    )
    BEGIN
        INSERT INTO [Catalog].[Category]
            (parent_id, name, slug, description, is_active)
        VALUES
            (NULL, N'Dekoratif Objeler', 'seed-decorative-objects',
             N'Yaşam alanları için dekoratif tasarım parçaları.', 1);
    END;

    SELECT @home_category_id = category_id
    FROM [Catalog].[Category]
    WHERE slug = 'seed-home-living';

    SELECT @decor_category_id = category_id
    FROM [Catalog].[Category]
    WHERE slug = 'seed-decorative-objects';

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[Product] WHERE slug = 'seed-ada-seramik-vazo'
    )
    BEGIN
        INSERT INTO [Catalog].[Product]
            (category_id, name, slug, description, is_active)
        VALUES
            (@decor_category_id, N'Ada Seramik Vazo', 'seed-ada-seramik-vazo',
             N'Sırlı yüzeyi ve sade formuyla raflar ve masalar için el yapımı seramik vazo.', 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[Product] WHERE slug = 'seed-luna-hasir-ayna'
    )
    BEGIN
        INSERT INTO [Catalog].[Product]
            (category_id, name, slug, description, is_active)
        VALUES
            (@decor_category_id, N'Luna Hasır Duvar Aynası', 'seed-luna-hasir-ayna',
             N'Doğal hasır çerçeveli, duvar kullanımına uygun dekoratif ayna.', 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[Product] WHERE slug = 'seed-mira-ahsap-lamba'
    )
    BEGIN
        INSERT INTO [Catalog].[Product]
            (category_id, name, slug, description, is_active)
        VALUES
            (@home_category_id, N'Mira Ahşap Masa Lambası', 'seed-mira-ahsap-lamba',
             N'Ahşap gövdeli, sıcak tonlu kumaş başlıklı masa lambası.', 1);
    END;

    SELECT @vase_product_id = product_id
    FROM [Catalog].[Product]
    WHERE slug = 'seed-ada-seramik-vazo';

    SELECT @mirror_product_id = product_id
    FROM [Catalog].[Product]
    WHERE slug = 'seed-luna-hasir-ayna';

    SELECT @lamp_product_id = product_id
    FROM [Catalog].[Product]
    WHERE slug = 'seed-mira-ahsap-lamba';

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductVariant] WHERE sku = 'SEED-ADA-KUCUK'
    )
    BEGIN
        INSERT INTO [Catalog].[ProductVariant]
            (product_id, color, size, base_price, discount_price, kdv_rate, sku, stock, is_active)
        VALUES
            (@vase_product_id, N'Kum', N'Küçük', 1190.00, 990.00, 20.00, 'SEED-ADA-KUCUK', 20, 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductVariant] WHERE sku = 'SEED-ADA-ORTA'
    )
    BEGIN
        INSERT INTO [Catalog].[ProductVariant]
            (product_id, color, size, base_price, discount_price, kdv_rate, sku, stock, is_active)
        VALUES
            (@vase_product_id, N'Kum', N'Orta', 1490.00, 1290.00, 20.00, 'SEED-ADA-ORTA', 14, 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductVariant] WHERE sku = 'SEED-LUNA-50'
    )
    BEGIN
        INSERT INTO [Catalog].[ProductVariant]
            (product_id, color, size, base_price, discount_price, kdv_rate, sku, stock, is_active)
        VALUES
            (@mirror_product_id, N'Doğal', N'50 cm', 2490.00, NULL, 20.00, 'SEED-LUNA-50', 12, 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductVariant] WHERE sku = 'SEED-LUNA-60'
    )
    BEGIN
        INSERT INTO [Catalog].[ProductVariant]
            (product_id, color, size, base_price, discount_price, kdv_rate, sku, stock, is_active)
        VALUES
            (@mirror_product_id, N'Ceviz', N'60 cm', 3190.00, 2890.00, 20.00, 'SEED-LUNA-60', 8, 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductVariant] WHERE sku = 'SEED-MIRA-MESE'
    )
    BEGIN
        INSERT INTO [Catalog].[ProductVariant]
            (product_id, color, size, base_price, discount_price, kdv_rate, sku, stock, is_active)
        VALUES
            (@lamp_product_id, N'Meşe', N'Küçük', 1890.00, 1690.00, 20.00, 'SEED-MIRA-MESE', 16, 1);
    END;

    IF NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductVariant] WHERE sku = 'SEED-MIRA-CEVIZ'
    )
    BEGIN
        INSERT INTO [Catalog].[ProductVariant]
            (product_id, color, size, base_price, discount_price, kdv_rate, sku, stock, is_active)
        VALUES
            (@lamp_product_id, N'Ceviz', N'Orta', 2490.00, NULL, 20.00, 'SEED-MIRA-CEVIZ', 9, 1);
    END;

    SELECT @vase_variant_id = variant_id
    FROM [Catalog].[ProductVariant]
    WHERE sku = 'SEED-ADA-KUCUK';

    SELECT @mirror_variant_id = variant_id
    FROM [Catalog].[ProductVariant]
    WHERE sku = 'SEED-LUNA-50';

    SELECT @lamp_variant_id = variant_id
    FROM [Catalog].[ProductVariant]
    WHERE sku = 'SEED-MIRA-MESE';

    INSERT INTO [Catalog].[ProductImage]
        (product_id, variant_id, image_url, alt_text, display_order, is_primary)
    SELECT @vase_product_id, NULL,
        'https://images.unsplash.com/photo-1578500494198-246f612d3b3d?auto=format&fit=crop&w=1200&q=85',
        N'Ada Seramik Vazo — ürün fotoğrafı', 0,
        CASE WHEN EXISTS (
            SELECT 1 FROM [Catalog].[ProductImage]
            WHERE product_id = @vase_product_id AND variant_id IS NULL AND is_primary = 1
        ) THEN 0 ELSE 1 END
    WHERE NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductImage]
        WHERE product_id = @vase_product_id AND variant_id IS NULL
          AND image_url = 'https://images.unsplash.com/photo-1578500494198-246f612d3b3d?auto=format&fit=crop&w=1200&q=85'
    );

    INSERT INTO [Catalog].[ProductImage]
        (product_id, variant_id, image_url, alt_text, display_order, is_primary)
    SELECT @vase_product_id, @vase_variant_id,
        'https://images.unsplash.com/photo-1578749556568-bc2c40e68b61?auto=format&fit=crop&w=1200&q=85',
        N'Ada Seramik Vazo — küçük boy seçeneği', 1,
        CASE WHEN EXISTS (
            SELECT 1 FROM [Catalog].[ProductImage]
            WHERE product_id = @vase_product_id AND variant_id = @vase_variant_id AND is_primary = 1
        ) THEN 0 ELSE 1 END
    WHERE NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductImage]
        WHERE product_id = @vase_product_id AND variant_id = @vase_variant_id
          AND image_url = 'https://images.unsplash.com/photo-1578749556568-bc2c40e68b61?auto=format&fit=crop&w=1200&q=85'
    );

    INSERT INTO [Catalog].[ProductImage]
        (product_id, variant_id, image_url, alt_text, display_order, is_primary)
    SELECT @mirror_product_id, NULL,
        'https://images.unsplash.com/photo-1618221195710-dd6b41faaea6?auto=format&fit=crop&w=1200&q=85',
        N'Luna Hasır Duvar Aynası — ürün fotoğrafı', 0,
        CASE WHEN EXISTS (
            SELECT 1 FROM [Catalog].[ProductImage]
            WHERE product_id = @mirror_product_id AND variant_id IS NULL AND is_primary = 1
        ) THEN 0 ELSE 1 END
    WHERE NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductImage]
        WHERE product_id = @mirror_product_id AND variant_id IS NULL
          AND image_url = 'https://images.unsplash.com/photo-1618221195710-dd6b41faaea6?auto=format&fit=crop&w=1200&q=85'
    );

    INSERT INTO [Catalog].[ProductImage]
        (product_id, variant_id, image_url, alt_text, display_order, is_primary)
    SELECT @mirror_product_id, @mirror_variant_id,
        'https://images.unsplash.com/photo-1616486338812-3dadae4b4ace?auto=format&fit=crop&w=1200&q=85',
        N'Luna Hasır Duvar Aynası — doğal çerçeve seçeneği', 1,
        CASE WHEN EXISTS (
            SELECT 1 FROM [Catalog].[ProductImage]
            WHERE product_id = @mirror_product_id AND variant_id = @mirror_variant_id AND is_primary = 1
        ) THEN 0 ELSE 1 END
    WHERE NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductImage]
        WHERE product_id = @mirror_product_id AND variant_id = @mirror_variant_id
          AND image_url = 'https://images.unsplash.com/photo-1616486338812-3dadae4b4ace?auto=format&fit=crop&w=1200&q=85'
    );

    INSERT INTO [Catalog].[ProductImage]
        (product_id, variant_id, image_url, alt_text, display_order, is_primary)
    SELECT @lamp_product_id, NULL,
        'https://images.unsplash.com/photo-1507473885765-e6ed057f782c?auto=format&fit=crop&w=1200&q=85',
        N'Mira Ahşap Masa Lambası — ürün fotoğrafı', 0,
        CASE WHEN EXISTS (
            SELECT 1 FROM [Catalog].[ProductImage]
            WHERE product_id = @lamp_product_id AND variant_id IS NULL AND is_primary = 1
        ) THEN 0 ELSE 1 END
    WHERE NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductImage]
        WHERE product_id = @lamp_product_id AND variant_id IS NULL
          AND image_url = 'https://images.unsplash.com/photo-1507473885765-e6ed057f782c?auto=format&fit=crop&w=1200&q=85'
    );

    INSERT INTO [Catalog].[ProductImage]
        (product_id, variant_id, image_url, alt_text, display_order, is_primary)
    SELECT @lamp_product_id, @lamp_variant_id,
        'https://images.unsplash.com/photo-1524484485831-a92ffc0de03f?auto=format&fit=crop&w=1200&q=85',
        N'Mira Ahşap Masa Lambası — meşe seçeneği', 1,
        CASE WHEN EXISTS (
            SELECT 1 FROM [Catalog].[ProductImage]
            WHERE product_id = @lamp_product_id AND variant_id = @lamp_variant_id AND is_primary = 1
        ) THEN 0 ELSE 1 END
    WHERE NOT EXISTS (
        SELECT 1 FROM [Catalog].[ProductImage]
        WHERE product_id = @lamp_product_id AND variant_id = @lamp_variant_id
          AND image_url = 'https://images.unsplash.com/photo-1524484485831-a92ffc0de03f?auto=format&fit=crop&w=1200&q=85'
    );

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
GO

SELECT
    c.name AS category_name,
    p.product_id,
    p.name AS product_name,
    p.slug,
    v.variant_id,
    v.sku,
    v.color,
    v.size,
    COALESCE(v.discount_price, v.base_price) AS display_price,
    v.stock,
    image.image_url AS primary_image_url
FROM [Catalog].[Product] AS p
INNER JOIN [Catalog].[Category] AS c ON c.category_id = p.category_id
INNER JOIN [Catalog].[ProductVariant] AS v ON v.product_id = p.product_id
LEFT JOIN [Catalog].[ProductImage] AS image
    ON image.product_id = p.product_id
   AND image.variant_id IS NULL
   AND image.is_primary = 1
WHERE p.slug IN (
    'seed-ada-seramik-vazo',
    'seed-luna-hasir-ayna',
    'seed-mira-ahsap-lamba'
)
ORDER BY p.product_id, v.variant_id;
GO
